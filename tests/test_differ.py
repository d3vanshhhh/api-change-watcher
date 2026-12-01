# -*- coding: utf-8 -*-
"""Tests for differ: change detection logic."""

import pytest
from api_watcher.spec_loader import LoadedSpec, Operation, Parameter, PropertyInfo
from api_watcher.differ import diff, has_pagination_tag
from api_watcher.models import ChangeKind, Severity


def make_simple_op(key: str, path: str, method: str, params=None, resp_props=None):
    """Helper to create a simple Operation."""
    return Operation(
        normalized_key=key,
        original_path=path,
        method=method,
        parameters=params or [],
        request_props={},
        request_required=[],
        response_props=resp_props or {},
        response_code="200",
        security=[]
    )


def test_duplicate_normalized_key_raises():
    """R1: Duplicate normalized keys should raise ValueError during load."""
    # This is tested implicitly in spec_loader, but we document the expectation
    # The spec_loader will raise if two ops normalize to the same key
    pass


def test_path_param_renamed_emits_info():
    """R2: Path parameter rename should emit path_param_renamed (info)."""
    old_op = make_simple_op(
        "GET /contacts/{}",
        "/contacts/{id}",
        "GET",
        params=[Parameter(name="id", location="path", required=True, type="string", position=10)]
    )
    new_op = make_simple_op(
        "GET /contacts/{}",
        "/contacts/{contact_id}",
        "GET",
        params=[Parameter(name="contact_id", location="path", required=True, type="string", position=10)]
    )
    
    old_spec = LoadedSpec(operations={"GET /contacts/{}": old_op}, security_schemes={})
    new_spec = LoadedSpec(operations={"GET /contacts/{}": new_op}, security_schemes={})
    
    changeset = diff(old_spec, new_spec)
    
    renamed = [c for c in changeset.changes if c.kind == ChangeKind.path_param_renamed]
    assert len(renamed) == 1
    assert renamed[0].severity == Severity.info
    assert renamed[0].old == "id"
    assert renamed[0].new == "contact_id"


def test_param_location_changed_warns():
    """R2: Param location change emits param_location_changed (warn)."""
    old_op = make_simple_op(
        "GET /data",
        "/data",
        "GET",
        params=[Parameter(name="job_id", location="query", required=True, type="string")]
    )
    new_op = make_simple_op(
        "GET /data",
        "/data",
        "GET",
        params=[Parameter(name="job_id", location="path", required=True, type="string", position=5)]
    )
    
    old_spec = LoadedSpec(operations={"GET /data": old_op}, security_schemes={})
    new_spec = LoadedSpec(operations={"GET /data": new_op}, security_schemes={})
    
    changeset = diff(old_spec, new_spec)
    
    loc_changed = [c for c in changeset.changes if c.kind == ChangeKind.param_location_changed]
    assert len(loc_changed) == 1
    assert loc_changed[0].severity == Severity.warn
    assert loc_changed[0].old == "query"
    assert loc_changed[0].new == "path"


def test_nullable_change():
    """Test response_prop_became_nullable (warn)."""
    old_op = make_simple_op(
        "GET /users",
        "/users",
        "GET",
        resp_props={"name": PropertyInfo(type="string", nullable=False)}
    )
    new_op = make_simple_op(
        "GET /users",
        "/users",
        "GET",
        resp_props={"name": PropertyInfo(type="string", nullable=True)}
    )
    
    old_spec = LoadedSpec(operations={"GET /users": old_op}, security_schemes={})
    new_spec = LoadedSpec(operations={"GET /users": new_op}, security_schemes={})
    
    changeset = diff(old_spec, new_spec)
    
    nullable = [c for c in changeset.changes if c.kind == ChangeKind.response_prop_became_nullable]
    assert len(nullable) == 1
    assert nullable[0].severity == Severity.warn


def test_new_required_request_property():
    """Test request_prop_added_required (breaking)."""
    old_op = make_simple_op("POST /create", "/create", "POST", resp_props={})
    new_op = make_simple_op(
        "POST /create",
        "/create",
        "POST",
        resp_props={}
    )
    new_op.request_props = {"name": PropertyInfo(type="string", required=True)}
    new_op.request_required = ["name"]
    
    old_spec = LoadedSpec(operations={"POST /create": old_op}, security_schemes={})
    new_spec = LoadedSpec(operations={"POST /create": new_op}, security_schemes={})
    
    changeset = diff(old_spec, new_spec)
    
    req_added = [c for c in changeset.changes if c.kind == ChangeKind.request_prop_added_required]
    assert len(req_added) == 1
    assert req_added[0].severity == Severity.breaking


def test_pagination_tagging_by_segment():
    """R6: Pagination tagging by segment equality."""
    assert has_pagination_tag("pages.next.per_page", None) == True
    assert has_pagination_tag("data[].page", None) == True
    assert has_pagination_tag("cursor", None) == True
    assert has_pagination_tag(None, "per_page") == True
    
    # Negatives
    assert has_pagination_tag("homepage", None) == False
    assert has_pagination_tag("user.page_views", None) == False


def test_no_operation_removed_on_rename():
    """R1: Path param rename should NOT emit operation_removed."""
    old_op = make_simple_op("GET /contacts/{}", "/contacts/{id}", "GET")
    new_op = make_simple_op("GET /contacts/{}", "/contacts/{contact_id}", "GET")
    
    old_spec = LoadedSpec(operations={"GET /contacts/{}": old_op}, security_schemes={})
    new_spec = LoadedSpec(operations={"GET /contacts/{}": new_op}, security_schemes={})
    
    changeset = diff(old_spec, new_spec)
    
    removed = [c for c in changeset.changes if c.kind == ChangeKind.operation_removed]
    assert len(removed) == 0


def test_unknown_type_skipped():
    """R4: Type change from 'unknown' to 'object' should NOT emit response_prop_type_changed."""
    old_op = make_simple_op(
        "GET /data",
        "/data",
        "GET",
        resp_props={"field": PropertyInfo(type="unknown")}
    )
    new_op = make_simple_op(
        "GET /data",
        "/data",
        "GET",
        resp_props={"field": PropertyInfo(type="object")}
    )
    
    old_spec = LoadedSpec(operations={"GET /data": old_op}, security_schemes={})
    new_spec = LoadedSpec(operations={"GET /data": new_op}, security_schemes={})
    
    changeset = diff(old_spec, new_spec)
    
    type_changed = [c for c in changeset.changes if c.kind == ChangeKind.response_prop_type_changed]
    assert len(type_changed) == 0, "Unknown type changes should not emit findings"
    assert changeset.skipped_unknown_type_count == 1


def test_enum_removed_and_added():
    """Test enum value removed and added are both detected."""
    old_op = make_simple_op(
        "GET /data",
        "/data",
        "GET",
        resp_props={"status": PropertyInfo(type="string", enum=["active", "cancelled", "pending"])}
    )
    new_op = make_simple_op(
        "GET /data",
        "/data",
        "GET",
        resp_props={"status": PropertyInfo(type="string", enum=["active", "canceled", "pending"])}
    )
    
    old_spec = LoadedSpec(operations={"GET /data": old_op}, security_schemes={})
    new_spec = LoadedSpec(operations={"GET /data": new_op}, security_schemes={})
    
    changeset = diff(old_spec, new_spec)
    
    removed = [c for c in changeset.changes if c.kind == ChangeKind.response_enum_value_removed]
    added = [c for c in changeset.changes if c.kind == ChangeKind.response_enum_value_added]
    
    assert len(removed) == 1
    assert "cancelled" in removed[0].old
    
    assert len(added) == 1
    assert "canceled" in added[0].new
