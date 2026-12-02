# -*- coding: utf-8 -*-
import httpx
import pytest

from api_watcher.candidates import Candidate
from api_watcher.llm import chain as chain_mod
from api_watcher.llm.chain import build_chain, propose
from api_watcher.llm.providers import GroqProvider, ProviderError
from api_watcher.manifest import Column
from api_watcher.verifier import verify
from helpers import P, manifest, op, spec

GOOD = {"decision": "apply", "fix_kind": "replace_field_path", "new_value": "data[].contact.email",
        "new_style": "", "confidence": "high", "rationale": "moved"}
HALLUCINATED = dict(GOOD, new_value="data[].contact.mail")
ABSTAIN = {"decision": "abstain", "fix_kind": "none", "new_value": "", "new_style": "",
           "confidence": "low", "rationale": "unsure"}
INVALID = dict(GOOD, fix_kind="bogus")


class Fake:
    def __init__(self, name, responses):
        self.name, self.model, self.calls, self._r = name, name + "-model", 0, list(responses)

    def generate(self, prompt, schema, context=None):
        self.calls += 1
        r = self._r.pop(0) if len(self._r) > 1 else self._r[0]
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def clear_cache():
    chain_mod._PROPOSAL_CACHE.clear()
    yield
    chain_mod._PROPOSAL_CACHE.clear()


@pytest.fixture
def sc():
    m = manifest(columns=[Column(name="email", path="data[].email", type="string")])
    s = spec(op("GET /users", {"data[]": P("array"), "data[].contact.email": P("string")}))
    vs = verify(m, s)
    v = next(x for x in vs if x.kind == "path_missing")
    base = {x.key for x in vs if x.severity == "blocking"}
    cands = [Candidate(id="c1", fix_kind="replace_field_path", value="data[].contact.email",
                       similarity=1.0, basis="move")]
    return m, s, v, base, cands


def go(sc, chain, cands=None):
    m, s, v, base, c = sc
    return propose(v, c if cands is None else cands, s, m, chain, base)


def test_valid_pick(sc):
    a = Fake("a", [GOOD])
    prop, src, audit = go(sc, [a])
    assert prop.new_value == "data[].contact.email" and src == "llm:a"
    assert audit[-1].outcome == "ok"


def test_hallucination_rejected_twice_then_next_provider(sc):
    a, b = Fake("a", [HALLUCINATED]), Fake("b", [GOOD])
    prop, src, audit = go(sc, [a, b])
    assert src == "llm:b" and a.calls == 2
    assert [e.outcome for e in audit] == ["verifier_rejected", "ok"]


def test_invalid_schema_then_valid_on_retry(sc):
    a = Fake("a", [INVALID, GOOD])
    prop, src, _ = go(sc, [a])
    assert src == "llm:a" and a.calls == 2


def test_http_429_falls_through(sc):
    a, b = Fake("a", [ProviderError("HTTP 429")]), Fake("b", [GOOD])
    _, src, audit = go(sc, [a, b])
    assert src == "llm:b" and audit[0].outcome == "http_error"


def test_bad_json_falls_through(sc):
    a, b = Fake("a", [ProviderError("Bad JSON: x")]), Fake("b", [GOOD])
    _, src, audit = go(sc, [a, b])
    assert src == "llm:b" and audit[0].outcome == "bad_json"


def test_connect_error_is_mapped_not_raised(monkeypatch):
    def boom(self, *a, **k):
        raise httpx.ConnectError("nope")
    monkeypatch.setattr(httpx.Client, "post", boom)
    with pytest.raises(ProviderError) as e:
        GroqProvider("sentinel-key-123", "m").generate("p", {}, {})
    assert "sentinel-key-123" not in str(e.value)


def test_key_is_redacted_from_provider_errors(monkeypatch):
    def fake_post(self, *a, **k):
        return httpx.Response(400, text="invalid key sentinel-key-123")
    monkeypatch.setattr(httpx.Client, "post", fake_post)
    with pytest.raises(ProviderError) as e:
        GroqProvider("sentinel-key-123", "m").generate("p", {}, {})
    assert "sentinel-key-123" not in str(e.value)


def test_valid_abstain_stops_the_chain(sc):
    a, b = Fake("a", [ABSTAIN]), Fake("b", [GOOD])
    prop, src, audit = go(sc, [a, b])
    assert prop is None and src == "none" and b.calls == 0
    assert audit[0].outcome == "abstained"


def test_fallback_with_empty_chain_and_single_candidate(sc):
    prop, src, _ = go(sc, [])
    assert src == "deterministic_fallback" and prop.new_value == "data[].contact.email"


def test_fallback_after_all_providers_fail(sc):
    a = Fake("a", [HALLUCINATED])
    _, src, audit = go(sc, [a])
    assert src == "deterministic_fallback"
    assert [e.outcome for e in audit] == ["verifier_rejected", "ok"]


def test_no_fallback_with_two_candidates(sc):
    two = sc[4] + [Candidate(id="c2", fix_kind="replace_field_path", value="data[].other.email",
                             similarity=1.0, basis="move")]
    prop, src, _ = go(sc, [], cands=two)
    assert prop is None and src == "none"


def test_no_fallback_for_pagination(sc):
    pg = [Candidate(id="c1", fix_kind="update_pagination", value="pages.next",
                    similarity=1.0, basis="pagination_parent", style="link")]
    prop, src, _ = go(sc, [], cands=pg)
    assert prop is None and src == "none"


def test_build_chain_from_environment(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq,gemini")
    assert [p.name for p in build_chain()] == ["groq"]
    monkeypatch.delenv("GROQ_API_KEY")
    assert build_chain() == []
    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.setenv("GEMINI_API_KEY", "y")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "gemini,groq")
    assert [p.name for p in build_chain()] == ["gemini", "groq"]
    assert [p.name for p in build_chain(simulate_bad=True)] == ["mock_bad"]
