# -*- coding: utf-8 -*-
"""FastAPI app. The spec pair is FIXED: no endpoint accepts paths, URLs or manifests."""
import os
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool

from .llm.chain import build_chain
from .pipeline import analyze

ROOT = Path(__file__).resolve().parents[2]
OLD_SPEC = str(ROOT / "data" / "specs" / "2.16.yaml")
NEW_SPEC = str(ROOT / "data" / "specs" / "2.17.yaml")
MANIFEST = str(ROOT / "data" / "manifests" / "intercom_sample.yaml")
SCOPE = str(ROOT / "data" / "scope" / "intercom_read_ops.txt")
INDEX_HTML = Path(__file__).resolve().parent / "static" / "index.html"

MAX_BODY_BYTES = 1024
WINDOW_SECONDS = 3600
CACHE_TTL_SECONDS = 600

_lock = threading.Lock()
_state = {"report": None, "error": None}
_fix_cache = {}
_hits_by_ip = defaultdict(deque)
_hits_all = deque()


class FixRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    simulate_bad_llm: bool = False


def reset_runtime_state():
    with _lock:
        _fix_cache.clear()
        _hits_by_ip.clear()
        _hits_all.clear()


def _compute_deterministic():
    try:
        report = analyze(OLD_SPEC, NEW_SPEC, MANIFEST, scope_path=SCOPE, use_llm=False)
        with _lock:
            _state["report"] = report.model_dump(mode="json")
    except Exception as exc:  # keep the server alive; expose only the class name
        with _lock:
            _state["error"] = type(exc).__name__


@asynccontextmanager
async def lifespan(_app):
    threading.Thread(target=_compute_deterministic, daemon=True).start()
    yield


app = FastAPI(title="api-change-watcher", lifespan=lifespan)


def _env_int(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _client_ip(request: Request):
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _enforce_rate_limit(ip):
    per_ip = _env_int("FIX_LIMIT_PER_IP", 10)
    overall = _env_int("FIX_LIMIT_GLOBAL", 60)
    now = time.time()
    with _lock:
        mine = _hits_by_ip[ip]
        for dq in (mine, _hits_all):
            while dq and now - dq[0] > WINDOW_SECONDS:
                dq.popleft()
        if len(mine) >= per_ip or len(_hits_all) >= overall:
            oldest = mine[0] if mine else (_hits_all[0] if _hits_all else now)
            retry = max(1, int(WINDOW_SECONDS - (now - oldest)))
            raise HTTPException(status_code=429, detail="Rate limit reached. Please try again later.",
                                headers={"Retry-After": str(retry)})
        mine.append(now)
        _hits_all.append(now)


@app.get("/")
def index():
    return FileResponse(INDEX_HTML, media_type="text/html")


@app.get("/api/health")
def health():
    with _lock:
        ready = _state["report"] is not None
    return {"status": "ok", "ready": ready}


@app.get("/api/report")
def report():
    with _lock:
        rep, err = _state["report"], _state["error"]
    if rep is not None:
        return rep
    if err:
        return JSONResponse({"status": "error", "error": err}, status_code=500)
    return JSONResponse({"status": "warming"}, status_code=503)


@app.post("/api/fix")
async def fix(request: Request):
    _enforce_rate_limit(_client_ip(request))
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Request body too large")
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Request body too large")
    try:
        body = FixRequest.model_validate_json(raw if raw else b"{}")
    except ValidationError:
        raise HTTPException(status_code=422, detail="Invalid request body")

    chain = build_chain(simulate_bad=body.simulate_bad_llm)
    key = (body.simulate_bad_llm, tuple(p.name for p in chain))
    now = time.time()
    with _lock:
        hit = _fix_cache.get(key)
    if hit and now - hit[0] < CACHE_TTL_SECONDS:
        return hit[1]

    result = await run_in_threadpool(
        lambda: analyze(OLD_SPEC, NEW_SPEC, MANIFEST, scope_path=SCOPE,
                        use_llm=True, simulate_bad_llm=body.simulate_bad_llm))
    data = result.model_dump(mode="json")
    with _lock:
        _fix_cache[key] = (now, data)
    return data
