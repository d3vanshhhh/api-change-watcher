# -*- coding: utf-8 -*-
"""Pydantic models for API change tracking."""

from typing import Any, Optional
from enum import Enum
from pydantic import BaseModel, Field


class Severity(str, Enum):
    """Severity of a change."""
    breaking = "breaking"
    warn = "warn"
    info = "info"


class ChangeKind(str, Enum):
    """Kind of change detected."""
    # Breaking
    operation_removed = "operation_removed"
    param_removed = "param_removed"
    param_added_required = "param_added_required"
    param_became_required = "param_became_required"
    request_prop_removed = "request_prop_removed"
    request_prop_added_required = "request_prop_added_required"
    response_prop_removed = "response_prop_removed"
    response_prop_type_changed = "response_prop_type_changed"
    response_enum_value_removed = "response_enum_value_removed"
    security_changed = "security_changed"
    
    # Warn
    param_location_changed = "param_location_changed"
    param_type_changed = "param_type_changed"
    response_enum_value_added = "response_enum_value_added"
    response_prop_became_nullable = "response_prop_became_nullable"
    
    # Info
    operation_added = "operation_added"
    path_param_renamed = "path_param_renamed"
    response_prop_added = "response_prop_added"


SEVERITY_MAP = {
    ChangeKind.operation_removed: Severity.breaking,
    ChangeKind.param_removed: Severity.breaking,
    ChangeKind.param_added_required: Severity.breaking,
    ChangeKind.param_became_required: Severity.breaking,
    ChangeKind.request_prop_removed: Severity.breaking,
    ChangeKind.request_prop_added_required: Severity.breaking,
    ChangeKind.response_prop_removed: Severity.breaking,
    ChangeKind.response_prop_type_changed: Severity.breaking,
    ChangeKind.response_enum_value_removed: Severity.breaking,
    ChangeKind.security_changed: Severity.breaking,
    
    ChangeKind.param_location_changed: Severity.warn,
    ChangeKind.param_type_changed: Severity.warn,
    ChangeKind.response_enum_value_added: Severity.warn,
    ChangeKind.response_prop_became_nullable: Severity.warn,
    
    ChangeKind.operation_added: Severity.info,
    ChangeKind.path_param_renamed: Severity.info,
    ChangeKind.response_prop_added: Severity.info,
}


class Change(BaseModel):
    """A single detected change."""
    kind: ChangeKind
    severity: Severity
    op: str = Field(..., description="Normalized operation key (METHOD /path/{})")
    location: str = Field(..., description="Location of the change, e.g. 'param query per_page' or 'response 200 data[].field'")
    old: Optional[Any] = None
    new: Optional[Any] = None
    approx: bool = Field(default=False, description="True if this change involves a property under oneOf/anyOf approximation")
    tags: list[str] = Field(default_factory=list)


class SpecStats(BaseModel):
    """Statistics about a single spec."""
    approx_union_count: int = Field(default=0, description="Number of oneOf/anyOf unions flattened")
    cycle_refs: list[str] = Field(default_factory=list, description="$refs that formed cycles")
    missing_refs: list[str] = Field(default_factory=list, description="$refs that could not be resolved")


class ChangeSet(BaseModel):
    """Complete set of changes between two specs."""
    changes: list[Change] = Field(default_factory=list)
    old_stats: SpecStats = Field(default_factory=SpecStats)
    new_stats: SpecStats = Field(default_factory=SpecStats)
    skipped_unknown_type_count: int = Field(default=0, description="Type changes skipped because one or both sides were 'unknown'")
