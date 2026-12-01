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
