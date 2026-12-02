# -*- coding: utf-8 -*-
"""Tests for verifier, candidates, policy, and check_proposal."""

import pytest
from api_watcher.spec_loader import LoadedSpec, Operation, Parameter, PropertyInfo
from api_watcher.verifier import verify, check_proposal, Violation
from api_watcher.manifest import Manifest, Stream, Column, EnumDeclaration, PaginationConfig, Auth
from api_watcher.candidates import candidates_for
from api_watcher.policy import FixProposal, classify, apply_fix


def test_stable_violation_ids():
    """Stable IDs: same violation across two verify() runs has the same id and key."""
    manifest = Manifest(
        connector="test",
        api_version="1.0",
        auth=Auth(scheme="bearer"),
        streams=[
            Stream(
                name="users",
                op="GET /users",
                records_path="data[]",
                params=[],
                pagination=PaginationConfig(style="none"),
                columns=[Column(name="id", path="data[].id", type="string")],
                primary_key="id"
            )
        ]
    )
    
    spec = LoadedSpec(
        operations={
            "GET /users": Operation(
                normalized_key="GET /users",
                original_path="/users",
                method="GET",
                parameters=[],
                request_props={},
                request_required=[],
                response_props={"data[]": PropertyInfo(type="array")},
                response_code="200",
                security=[]
            )
        },
        security_schemes={"bearer": {"type": "http", "scheme": "bearer"}}
    )
    
    violations1 = verify(manifest, spec)
    violations2 = verify(manifest, spec)
    
    # Should have same violations
    assert len(violations1) == len(violations2)
    for v1, v2 in zip(violations1, violations2):
        assert v1.id == v2.id
        assert v1.key == v2.key


def test_enum_one_violation_per_stale_value():
    """enum_stale emits ONE violation PER stale value."""
    manifest = Manifest(
        connector="test",
        api_version="1.0",
        auth=Auth(scheme="bearer"),
        streams=[
            Stream(
                name="items",
                op="GET /items",
                records_path="data[]",
                params=[],
                pagination=PaginationConfig(style="none"),
                columns=[],
                enums=[EnumDeclaration(path="data[].status", known_values=["old1", "old2", "valid"])],
                primary_key="id"
            )
        ]
    )
    
    spec = LoadedSpec(
        operations={
            "GET /items": Operation(
                normalized_key="GET /items",
                original_path="/items",
                method="GET",
                parameters=[],
                request_props={},
                request_required=[],
                response_props={
                    "data[]": PropertyInfo(type="array"),
                    "data[].status": PropertyInfo(type="string", enum=["valid", "new1"])
                },
                response_code="200",
                security=[]
            )
        },
        security_schemes={"bearer": {"type": "http", "scheme": "bearer"}}
    )
    
    violations = verify(manifest, spec)
    stale_violations = [v for v in violations if v.kind == "enum_stale"]
    
    assert len(stale_violations) == 2  # One per stale value
    stale_values = [v.stale_values[0] for v in stale_violations]
    assert set(stale_values) == {"old1", "old2"}


def test_param_undeclared_only_when_truly_undeclared():
    """param_undeclared emitted ONLY if param is NOT declared in spec."""
    manifest = Manifest(
        connector="test",
        api_version="2.17",
        auth=Auth(scheme="bearer"),
        streams=[
            Stream(
                name="data",
                op="GET /data",
                records_path="data[]",
                params=["per_page", "starting_after"],
                undeclared_params=["per_page", "starting_after"],  # 2.17 declares them
                pagination=PaginationConfig(style="cursor", request_param="starting_after", response_path="pages.next"),
                columns=[],
                primary_key="id"
            )
        ]
    )
    
    spec = LoadedSpec(
        operations={
            "GET /data": Operation(
                normalized_key="GET /data",
                original_path="/data",
                method="GET",
                parameters=[
                    Parameter(name="per_page", location="query", required=False, type="integer"),
                    Parameter(name="starting_after", location="query", required=False, type="string")
                ],
                request_props={},
                request_required=[],
                response_props={
                    "data[]": PropertyInfo(type="array"),
                    "pages.next": PropertyInfo(type="string")
                },
                response_code="200",
                security=[]
            )
        },
        security_schemes={"bearer": {"type": "http", "scheme": "bearer"}}
    )
    
    violations = verify(manifest, spec)
    undeclared = [v for v in violations if v.kind == "param_undeclared"]
    
    assert len(undeclared) == 0  # Both params are now declared in spec


def test_candidate_descend_avatar():
    """AVATAR case: old node string, new node object with two string children -> TWO descend candidates."""
    old_spec = LoadedSpec(
        operations={
            "GET /admins": Operation(
                normalized_key="GET /admins",
                original_path="/admins",
                method="GET",
                parameters=[],
                request_props={},
                request_required=[],
                response_props={
                    "admins[]": PropertyInfo(type="array"),
                    "admins[].avatar": PropertyInfo(type="string")
                },
                response_code="200",
                security=[]
            )
        },
        security_schemes={}
    )
    
    new_spec = LoadedSpec(
        operations={
            "GET /admins": Operation(
                normalized_key="GET /admins",
                original_path="/admins",
                method="GET",
                parameters=[],
                request_props={},
                request_required=[],
                response_props={
                    "admins[]": PropertyInfo(type="array"),
                    "admins[].avatar": PropertyInfo(type="object"),
                    "admins[].avatar.image_url": PropertyInfo(type="string"),
                    "admins[].avatar.square_128": PropertyInfo(type="string")
                },
                response_code="200",
                security=[]
            )
        },
        security_schemes={}
    )
    
    violation = Violation(
        id="v-test",
        stream="admins",
        element_type="column",
        element="avatar",
        kind="type_mismatch",
        severity="blocking",
        detail="type mismatch",
        op="GET /admins",
        path="admins[].avatar",
        declared_type="string",
        spec_type="object"
    )
    
    candidates = candidates_for(violation, old_spec, new_spec)
    
    descend_cands = [c for c in candidates if c.basis == "descend"]
    assert len(descend_cands) == 2
    values = {c.value for c in descend_cands}
    assert values == {"admins[].avatar.image_url", "admins[].avatar.square_128"}


def test_check_proposal_resolves_one_while_others_remain():
    """check_proposal: proposal resolves one violation while two OTHER violations remain -> passed==True."""
    manifest = Manifest(
        connector="test",
        api_version="1.0",
        auth=Auth(scheme="bearer"),
        streams=[
            Stream(
                name="users",
                op="GET /users",
                records_path="data[]",
                params=[],
                pagination=PaginationConfig(style="none"),
                columns=[
                    Column(name="id", path="data[].id", type="string"),
                    Column(name="missing1", path="data[].missing1", type="string"),
                    Column(name="missing2", path="data[].missing2", type="string")
                ],
                primary_key="id"
            )
        ]
    )
    
    spec = LoadedSpec(
        operations={
            "GET /users": Operation(
                normalized_key="GET /users",
                original_path="/users",
                method="GET",
                parameters=[],
                request_props={},
                request_required=[],
                response_props={
                    "data[]": PropertyInfo(type="array"),
                    "data[].id": PropertyInfo(type="string"),
                    "data[].newname": PropertyInfo(type="string")
                },
                response_code="200",
                security=[]
            )
        },
        security_schemes={"bearer": {"type": "http", "scheme": "bearer"}}
    )
    
    violations = verify(manifest, spec)
    baseline_keys = {v.key for v in violations if v.severity == "blocking"}
    
    # Pick the violation for missing1
    violation = next(v for v in violations if v.element == "missing1")
    
    # Propose to fix it by renaming to newname
    proposal = FixProposal(
        decision="apply",
        fix_kind="replace_field_path",
        new_value="data[].newname",
        new_style="",
        confidence="high",
        rationale="Fix"
    )
    
    check = check_proposal(manifest, violation, proposal, spec, baseline_keys)
    
    # Should be resolved (missing1 fixed) and passed (no new blocking introduced)
    assert check.resolved == True
    assert check.passed == True


def test_classify_ambiguous_needs_review():
    """classify: len(candidates) >= 2 -> needs_review."""
    violation = Violation(
        id="v-test",
        stream="test",
        element_type="column",
        element="col",
        kind="path_missing",
        severity="blocking",
        detail="missing",
        op="GET /test",
        path="data[].col"
    )
    
    from api_watcher.candidates import Candidate
    candidates = [
        Candidate(id="c1", fix_kind="replace_field_path", value="data[].col1", similarity=0.9, basis="move"),
        Candidate(id="c2", fix_kind="replace_field_path", value="data[].col2", similarity=0.9, basis="move")
    ]
    
    proposal = FixProposal(
        decision="apply",
        fix_kind="replace_field_path",
        new_value="data[].col1",
        confidence="high",
        rationale="Pick first"
    )
    
    result = classify(violation, proposal, candidates, check=None)
    
    assert result.status == "needs_review"
    assert "ambiguous" in result.reason.lower() or "multiple" in result.reason.lower()


def test_classify_auto_verified():
    """classify: single candidate, matches proposal, check passed -> auto_verified."""
    violation = Violation(
        id="v-test",
        stream="test",
        element_type="column",
        element="col",
        kind="path_missing",
        severity="blocking",
        detail="missing",
        op="GET /test",
        path="data[].col"
    )
    
    from api_watcher.candidates import Candidate
    from api_watcher.verifier import ProposalCheck
    
    candidates = [
        Candidate(id="c1", fix_kind="replace_field_path", value="data[].new_col", similarity=1.0, basis="move")
    ]
    
    proposal = FixProposal(
        decision="apply",
        fix_kind="replace_field_path",
        new_value="data[].new_col",
        confidence="high",
        rationale="Exact match"
    )
    
    check = ProposalCheck(passed=True, resolved=True, introduced=[], reason="OK")
    
    result = classify(violation, proposal, candidates, check)
    
    assert result.status == "auto_verified"


def test_apply_fix_purity():
    """apply_fix is pure: input manifest unchanged."""
    manifest = Manifest(
        connector="test",
        api_version="1.0",
        auth=Auth(scheme="bearer"),
        streams=[
            Stream(
                name="users",
                op="GET /users",
                records_path="data[]",
                params=[],
                pagination=PaginationConfig(style="none"),
                columns=[Column(name="id", path="data[].old_path", type="string")],
                primary_key="id"
            )
        ]
    )
    
    violation = Violation(
        id="v-test",
        stream="users",
        element_type="column",
        element="id",
        kind="path_missing",
        severity="blocking",
        detail="missing",
        op="GET /users",
        path="data[].old_path"
    )
    
    proposal = FixProposal(
        decision="apply",
        fix_kind="replace_field_path",
        new_value="data[].new_path",
        confidence="high",
        rationale="Fix"
    )
    
    original_path = manifest.streams[0].columns[0].path
    
    result = apply_fix(manifest, violation, proposal)
    
    # Original unchanged
    assert manifest.streams[0].columns[0].path == original_path
    
    # Result changed
    assert result.streams[0].columns[0].path == "data[].new_path"


def test_baseline_blocking_on_216_is_zero():
    """P6: Baseline blocking on 2.16 == 0."""
    from api_watcher.spec_loader import load_spec
    from api_watcher.manifest import load_manifest
    
    old_spec = load_spec("data/specs/2.16.yaml")
    manifest = load_manifest("data/manifests/intercom_sample.yaml")
    
    violations = verify(manifest, old_spec)
    blocking = [v for v in violations if v.severity == "blocking"]
    
    assert len(blocking) == 0
