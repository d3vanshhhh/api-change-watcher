# -*- coding: utf-8 -*-
import pytest
import yaml

from api_watcher import pipeline
from api_watcher.manifest import Manifest
from api_watcher.pipeline import analyze
from api_watcher.spec_loader import load_spec
from api_watcher.verifier import verify

OLD, NEW, MAN = "data/specs/2.16.yaml", "data/specs/2.17.yaml", "data/manifests/intercom_sample.yaml"
SLA = "conversations[].sla_applied.sla_status"


@pytest.fixture(scope="module")
def rep():
    return analyze(OLD, NEW, MAN, use_llm=False)


def by_element(rep):
    return {f.violation.element: f for f in rep.findings}


def test_pair_and_in_scope_counts(rep):
    assert rep.pair == "2.16 -> 2.17"
    assert rep.in_scope_change_counts.breaking == 237 and rep.in_scope_change_counts.total == 654


def test_summary(rep):
    s = rep.summary
    assert (s.blocking, s.auto_verified, s.needs_review, s.cannot_fix, s.remaining_after_autofix) == (2, 1, 1, 0, 1)


def test_avatar_is_ambiguous_and_needs_review(rep):
    f = by_element(rep)["avatar"]
    assert f.status == "needs_review"
    vals = {c.value for c in f.candidates}
    assert "admins[].avatar.image_url" in vals and len(vals) >= 2


def test_sla_status_fixed_by_deterministic_fallback(rep):
    f = by_element(rep)[SLA]
    assert f.status == "auto_verified" and f.proposal_source == "deterministic_fallback"
    assert f.proposal.new_value == "canceled"


def test_manifest_after_and_pruned_params(rep):
    assert "api_version: '2.17'" in rep.manifest_after_yaml and "canceled" in rep.manifest_after_yaml
    assert rep.pruned_undeclared_params == ["contacts.per_page", "contacts.starting_after"]


def test_manifest_diff_is_readable(rep):
    assert rep.manifest_diff.startswith("--- before\n") and "\n+++ after\n" in rep.manifest_diff


def test_reverify_after_autofix_leaves_only_avatar(rep):
    after = Manifest(**yaml.safe_load(rep.manifest_after_yaml))
    blocking = [v for v in verify(after, load_spec(NEW)) if v.severity == "blocking"]
    assert [v.element for v in blocking] == ["avatar"]


def test_llm_cap(monkeypatch):
    class Abstainer:
        name, model, calls = "f", "f-model", 0

        def generate(self, prompt, schema, context=None):
            Abstainer.calls += 1
            return {"decision": "abstain", "fix_kind": "none", "new_value": "", "new_style": "",
                    "confidence": "low", "rationale": "x"}

    monkeypatch.setattr(pipeline, "LLM_CAP", 1)
    monkeypatch.setattr(pipeline, "build_chain", lambda simulate_bad=False: [Abstainer()])
    r = analyze(OLD, NEW, MAN, use_llm=True)
    first, second = r.findings
    assert first.proposal is None and first.status == "needs_review"
    assert second.status == "needs_review" and second.reason == "not drafted (cap)"
    assert Abstainer.calls == 1
