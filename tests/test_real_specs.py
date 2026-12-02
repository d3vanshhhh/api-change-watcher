# -*- coding: utf-8 -*-
"""Tests against real Intercom specs (P3, P4, P5 from Stage 4)."""

import pytest
from api_watcher.spec_loader import load_spec
from api_watcher.differ import diff
from api_watcher.models import ChangeKind


def load_scope():
    """Load the intercom_read_ops.txt scope file."""
    scope = set()
    with open("data/scope/intercom_read_ops.txt", "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                scope.add(line)
    return scope


@pytest.fixture(scope="module")
def specs_2_16():
    return load_spec("data/specs/2.16.yaml")


@pytest.fixture(scope="module")
def specs_2_17():
    return load_spec("data/specs/2.17.yaml")


@pytest.fixture(scope="module")
def scoped_changeset(specs_2_16, specs_2_17):
    scope = load_scope()
    return diff(specs_2_16, specs_2_17, scope)


def test_p3_pages_next_changed_to_string(specs_2_16, specs_2_17):
    """P3: For GET /admins/activity_logs, response_prop_removed for 'response 200 pages.next.starting_after', tagged 'pagination'."""
    changeset = diff(specs_2_16, specs_2_17, scope=None)
    
    # Look for GET /admins/activity_logs response_prop_removed for pages.next.starting_after
    removed_findings = [
        c for c in changeset.changes
        if c.kind == ChangeKind.response_prop_removed
        and c.op == "GET /admins/activity_logs"
        and "pages.next.starting_after" in c.location
    ]
    
    assert len(removed_findings) == 1, f"Expected exactly 1 response_prop_removed for pages.next.starting_after, got {len(removed_findings)}"
    finding = removed_findings[0]
    assert finding.location == "response 200 pages.next.starting_after"
    assert "pagination" in finding.tags


def test_p4_sla_status_enum_change(scoped_changeset):
    """P4: In-scope, 2.16 -> 2.17 reports response_enum_value_removed 'cancelled' and response_enum_value_added 'canceled' on conversations[].sla_applied.sla_status."""
    # Look for GET /conversations
    removed = [
        c for c in scoped_changeset.changes
        if c.kind == ChangeKind.response_enum_value_removed
        and c.op == "GET /conversations"
        and "sla_applied.sla_status" in str(c.location)
    ]
    
    added = [
        c for c in scoped_changeset.changes
        if c.kind == ChangeKind.response_enum_value_added
        and c.op == "GET /conversations"
        and "sla_applied.sla_status" in str(c.location)
    ]
    
    assert len(removed) == 1, f"Expected 1 enum removal for sla_status, got {len(removed)}"
    assert "cancelled" in str(removed[0].old), f"Expected 'cancelled' in removed values, got {removed[0].old}"
    
    assert len(added) == 1, f"Expected 1 enum addition for sla_status, got {len(added)}"
    assert "canceled" in str(added[0].new), f"Expected 'canceled' in added values, got {added[0].new}"
    
    # Also check POST /conversations/search
    removed_search = [
        c for c in scoped_changeset.changes
        if c.kind == ChangeKind.response_enum_value_removed
        and c.op == "POST /conversations/search"
        and "sla_applied.sla_status" in str(c.location)
    ]
    assert len(removed_search) == 1


def test_p5_admins_avatar_type_change(scoped_changeset):
    """P5: In-scope, GET /admins reports response_prop_type_changed for admins[].avatar (string -> object)."""
    findings = [
        c for c in scoped_changeset.changes
        if c.kind == ChangeKind.response_prop_type_changed
        and c.op == "GET /admins"
        and "admins[].avatar" in str(c.location)
    ]
    
    assert len(findings) == 1, f"Expected 1 type change for admins[].avatar, got {len(findings)}"
    assert findings[0].old == "string"
    assert findings[0].new == "object"


def test_p7_admins_avatar_violation_needs_review(specs_2_16, specs_2_17):
    """P7: Blocking type_mismatch for admins[].avatar with candidates containing admins[].avatar.image_url; status needs_review (ambiguous)."""
    from api_watcher.manifest import load_manifest
    from api_watcher.verifier import verify
    from api_watcher.candidates import candidates_for
    
    manifest = load_manifest("data/manifests/intercom_sample.yaml")
    violations = verify(manifest, specs_2_17)
    
    avatar_violations = [
        v for v in violations
        if v.stream == "admins" and v.element == "avatar" and v.kind == "type_mismatch"
    ]
    
    assert len(avatar_violations) == 1, f"Expected 1 avatar type_mismatch, got {len(avatar_violations)}"
    violation = avatar_violations[0]
    
    # Check candidates
    candidates = candidates_for(violation, specs_2_16, specs_2_17)
    
    candidate_values = [c.value for c in candidates]
    assert "admins[].avatar.image_url" in candidate_values, f"Expected image_url candidate, got {candidate_values}"
    
    # Should be ambiguous (2 candidates: image_url and square_128)
    assert len(candidates) >= 2, f"Expected ambiguous candidates, got {len(candidates)}"


def test_p8_sla_status_enum_auto_verified():
    """P8: enum_stale for 'cancelled' with exactly one candidate 'canceled'; status auto_verified once check passes."""
    from api_watcher.spec_loader import load_spec
    from api_watcher.manifest import load_manifest
    from api_watcher.verifier import verify, check_proposal
    from api_watcher.candidates import candidates_for
    from api_watcher.policy import FixProposal, classify
    
    old_spec = load_spec("data/specs/2.16.yaml")
    new_spec = load_spec("data/specs/2.17.yaml")
    manifest = load_manifest("data/manifests/intercom_sample.yaml")
    
    violations = verify(manifest, new_spec)
    baseline_keys = {v.key for v in violations if v.severity == "blocking"}
    
    sla_violations = [
        v for v in violations
        if v.stream == "conversations" and "sla_status" in v.element and v.kind == "enum_stale"
    ]
    
    # Find the one with "cancelled"
    cancelled_violation = next((v for v in sla_violations if v.stale_values == ["cancelled"]), None)
    
    assert cancelled_violation is not None, "Expected enum_stale violation for 'cancelled'"
    
    # Check candidates
    candidates = candidates_for(cancelled_violation, old_spec, new_spec)
    
    assert len(candidates) == 1, f"Expected exactly 1 candidate, got {len(candidates)}"
    assert candidates[0].value == "canceled", f"Expected 'canceled', got {candidates[0].value}"
    
    # Simulate proposal
    proposal = FixProposal(
        decision="apply",
        fix_kind="map_enum_value",
        new_value="canceled",
        confidence="high",
        rationale="Spelling correction"
    )
    
    # Check proposal
    check = check_proposal(manifest, cancelled_violation, proposal, new_spec, baseline_keys)
    
    assert check.passed, f"Expected check to pass, got {check.reason}"
    
    # Classify
    classification = classify(cancelled_violation, proposal, candidates, check)
    
    assert classification.status == "auto_verified", f"Expected auto_verified, got {classification.status}"


def test_p9_other_blocking_and_warnings():
    """P9: Report all other blocking violations and warnings for the 4 streams."""
    from api_watcher.spec_loader import load_spec
    from api_watcher.manifest import load_manifest
    from api_watcher.verifier import verify
    
    new_spec = load_spec("data/specs/2.17.yaml")
    manifest = load_manifest("data/manifests/intercom_sample.yaml")
    
    violations = verify(manifest, new_spec)
    
    # Group by stream
    by_stream = {}
    for v in violations:
        if v.stream not in by_stream:
            by_stream[v.stream] = {"blocking": [], "warnings": []}
        
        if v.severity == "blocking":
            by_stream[v.stream]["blocking"].append(f"{v.kind}:{v.element}")
        else:
            by_stream[v.stream]["warnings"].append(f"{v.kind}:{v.element}")
    
    print("\nP9 Report:")
    print("Stream         | Blocking | Warnings")
    print("---------------|----------|----------")
    for stream in ["contacts", "companies", "conversations", "admins"]:
        blocking = by_stream.get(stream, {}).get("blocking", [])
        warnings = by_stream.get(stream, {}).get("warnings", [])
        
        blocking_str = ", ".join(blocking) if blocking else "none"
        warnings_str = ", ".join(warnings) if warnings else "none"
        
        print(f"{stream:14} | {blocking_str:40} | {warnings_str}")
    
    # We expect:
    # - admins: type_mismatch:avatar
    # - conversations: enum_stale:conversations[].sla_applied.sla_status (cancelled)
    # - others: potentially warnings for undeclared params (but in 2.17 they're declared)
    
    # Assert the known ones
    assert len(by_stream.get("admins", {}).get("blocking", [])) == 1
    assert len(by_stream.get("conversations", {}).get("blocking", [])) == 1

