# -*- coding: utf-8 -*-
import time

import pytest
from fastapi.testclient import TestClient

from api_watcher import web


@pytest.fixture(scope="module")
def client():
    with TestClient(web.app) as c:
        for _ in range(120):
            if c.get("/api/health").json()["ready"]:
                break
            time.sleep(0.5)
        else:
            pytest.fail("report not ready after 60 s")
        yield c


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    web.reset_runtime_state()
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    yield
    web.reset_runtime_state()


def test_index_page(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "API change watcher" in r.text


def test_report_shape(client):
    j = client.get("/api/report").json()
    assert j["pair"] == "2.16 -> 2.17"
    assert (j["summary"]["blocking"], j["summary"]["auto_verified"], j["summary"]["needs_review"]) == (2, 1, 1)


def test_report_ignores_query_parameters(client):
    r = client.get("/api/report?path=/etc/passwd&url=http://example.com&manifest=x")
    assert r.status_code == 200 and r.json()["pair"] == "2.16 -> 2.17"


def test_fix_without_keys_uses_deterministic_fallback(client):
    r = client.post("/api/fix", json={"simulate_bad_llm": False})
    assert r.status_code == 200
    j = r.json()
    assert j["providers_configured"] == [] and j["summary"]["auto_verified"] == 1


def test_fix_with_simulated_bad_llm_rejects_then_falls_back(client):
    j = client.post("/api/fix", json={"simulate_bad_llm": True}).json()
    outcomes = [a["outcome"] for f in j["findings"] for a in f["audit"]]
    assert "verifier_rejected" in outcomes and j["summary"]["auto_verified"] == 1


def test_unknown_field_is_422(client):
    assert client.post("/api/fix", json={"simulate_bad_llm": False, "path": "x"}).status_code == 422
    assert client.post("/api/fix", json={"manifest": "x"}).status_code == 422


def test_oversized_body_is_413(client):
    assert client.post("/api/fix", content=b"{" + b" " * 2000 + b"}").status_code == 413


def test_rate_limit(client, monkeypatch):
    monkeypatch.setenv("FIX_LIMIT_PER_IP", "2")
    codes = [client.post("/api/fix", json={"simulate_bad_llm": False}) for _ in range(3)]
    assert [c.status_code for c in codes] == [200, 200, 429]
    assert "retry-after" in codes[2].headers
