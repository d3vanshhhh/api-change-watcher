# -*- coding: utf-8 -*-
"""Diff two loaded specs and produce a ChangeSet (R6-R7)."""

import json
from typing import Optional
from .spec_loader import LoadedSpec, Parameter, PropertyInfo
from .models import Change, ChangeSet, ChangeKind, Severity, SEVERITY_MAP, SpecStats


PAGINATION_SEGMENTS = {"page", "pages", "per_page", "next", "starting_after", "scroll_param", "total_pages", "total_count", "cursor"}


def has_pagination_tag(location: str, param_name: Optional[str] = None) -> bool:
    """Check if location or param_name matches pagination keywords by segment equality (R6)."""
    if param_name and param_name in PAGINATION_SEGMENTS:
        return True
    
    # For property paths, split on "." and strip "[]", check each segment
    if location:
        parts = location.replace("[]", "").split(".")
        for part in parts:
            if part in PAGINATION_SEGMENTS:
                return True
    return False


def diff(old_spec: LoadedSpec, new_spec: LoadedSpec, scope: Optional[set[str]] = None) -> ChangeSet:
    """
    Compare two specs and return a ChangeSet (R6-R7).
    
    Args:
        old_spec: The old spec
        new_spec: The new spec
        scope: If given, only compare operations in this set (normalized keys)
    
    Returns:
        ChangeSet with all detected changes
    """
    changes = []
    skipped_unknown_type_count = 0
    
    old_ops = old_spec.operations
    new_ops = new_spec.operations
    
    # Filter by scope if provided
    if scope is not None:
        old_keys = set(old_ops.keys()) & scope
        new_keys = set(new_ops.keys()) & scope
    else:
        old_keys = set(old_ops.keys())
        new_keys = set(new_ops.keys())
    
    # A: Operations removed/added
    removed_ops = old_keys - new_keys
    for op_key in sorted(removed_ops):
        changes.append(Change(
            kind=ChangeKind.operation_removed,
            severity=SEVERITY_MAP[ChangeKind.operation_removed],
            op=op_key,
            location="operation",
            old=old_ops[op_key].original_path,
            new=None,
            tags=[]
        ))
    
    added_ops = new_keys - old_keys
    for op_key in sorted(added_ops):
        changes.append(Change(
            kind=ChangeKind.operation_added,
            severity=SEVERITY_MAP[ChangeKind.operation_added],
            op=op_key,
            location="operation",
            old=None,
            new=new_ops[op_key].original_path,
            tags=[]
        ))
    
    # Compare common operations
    for op_key in sorted(old_keys & new_keys):
        old_op = old_ops[op_key]
        new_op = new_ops[op_key]
        
        # R2: Check for path parameter renames (by position)
        old_path_params = [p for p in old_op.parameters if p.location == "path"]
        new_path_params = [p for p in new_op.parameters if p.location == "path"]
        
        # Sort by position
        old_path_params.sort(key=lambda p: p.position if p.position is not None else 0)
        new_path_params.sort(key=lambda p: p.position if p.position is not None else 0)
        
        if len(old_path_params) == len(new_path_params):
            for old_p, new_p in zip(old_path_params, new_path_params):
                if old_p.name != new_p.name:
                    changes.append(Change(
                        kind=ChangeKind.path_param_renamed,
                        severity=SEVERITY_MAP[ChangeKind.path_param_renamed],
                        op=op_key,
                        location=f"param path {old_p.name}",
                        old=old_p.name,
                        new=new_p.name,
                        tags=[]
                    ))
        
        # B: Parameter changes
        # First check for location changes (R2): a param with the same name but different location
        all_old_params_by_name = {p.name: p for p in old_op.parameters}
        all_new_params_by_name = {p.name: p for p in new_op.parameters}
        common_param_names = set(all_old_params_by_name.keys()) & set(all_new_params_by_name.keys())
        
        for name in common_param_names:
            old_p = all_old_params_by_name[name]
            new_p = all_new_params_by_name[name]
            if old_p.location != new_p.location:
                tags = []
                if has_pagination_tag(None, name):
                    tags.append("pagination")
                changes.append(Change(
                    kind=ChangeKind.param_location_changed,
                    severity=SEVERITY_MAP[ChangeKind.param_location_changed],
                    op=op_key,
                    location=f"param {name}",
                    old=old_p.location,
                    new=new_p.location,
                    tags=tags
                ))
        
        # Now handle other param changes (non-path params keyed by (name, in))
        old_params_dict = {(p.name, p.location): p for p in old_op.parameters if p.location != "path"}
        new_params_dict = {(p.name, p.location): p for p in new_op.parameters if p.location != "path"}
        
        old_param_keys = set(old_params_dict.keys())
        new_param_keys = set(new_params_dict.keys())
        
        # B1: Parameter removed
        for pk in old_param_keys - new_param_keys:
            pname, ploc = pk
            tags = []
            if has_pagination_tag(None, pname):
                tags.append("pagination")
            changes.append(Change(
                kind=ChangeKind.param_removed,
                severity=SEVERITY_MAP[ChangeKind.param_removed],
                op=op_key,
                location=f"param {ploc} {pname}",
                old=pname,
                new=None,
                tags=tags
            ))
        
        # B2: Required parameter added or became required
        for pk in new_param_keys:
            new_p = new_params_dict[pk]
            tags = []
            if has_pagination_tag(None, new_p.name):
                tags.append("pagination")
            
            if pk in old_param_keys:
                old_p = old_params_dict[pk]
                if not old_p.required and new_p.required:
                    changes.append(Change(
                        kind=ChangeKind.param_became_required,
                        severity=SEVERITY_MAP[ChangeKind.param_became_required],
                        op=op_key,
                        location=f"param {new_p.location} {new_p.name}",
                        old=False,
                        new=True,
                        tags=tags
                    ))
                # Type change (warn)
                if old_p.type != new_p.type and old_p.type != "unknown" and new_p.type != "unknown":
                    changes.append(Change(
                        kind=ChangeKind.param_type_changed,
                        severity=SEVERITY_MAP[ChangeKind.param_type_changed],
                        op=op_key,
                        location=f"param {new_p.location} {new_p.name}",
                        old=old_p.type,
                        new=new_p.type,
                        tags=tags
                    ))
            else:
                # New parameter
                if new_p.required:
                    changes.append(Change(
                        kind=ChangeKind.param_added_required,
                        severity=SEVERITY_MAP[ChangeKind.param_added_required],
                        op=op_key,
                        location=f"param {new_p.location} {new_p.name}",
                        old=None,
                        new=new_p.name,
                        tags=tags
                    ))
        
        # C: Request body changes
        old_req_props = set(old_op.request_props.keys())
        new_req_props = set(new_op.request_props.keys())
        
        for prop in old_req_props - new_req_props:
            changes.append(Change(
                kind=ChangeKind.request_prop_removed,
                severity=SEVERITY_MAP[ChangeKind.request_prop_removed],
                op=op_key,
                location=f"request {prop}",
                old=prop,
                new=None,
                approx=old_op.request_props[prop].approx,
                tags=[]
            ))
        
        old_req_req = set(old_op.request_required)
        new_req_req = set(new_op.request_required)
        for prop in new_req_req:
            if prop in new_req_props:
                if prop not in old_req_req:
                    changes.append(Change(
                        kind=ChangeKind.request_prop_added_required,
                        severity=SEVERITY_MAP[ChangeKind.request_prop_added_required],
                        op=op_key,
                        location=f"request {prop}",
                        old=prop if prop in old_req_props else None,
                        new=prop,
                        approx=new_op.request_props[prop].approx,
                        tags=[]
                    ))
        
        # D: Response changes
        old_resp_props = old_op.response_props
        new_resp_props = new_op.response_props
        
        old_resp_keys = set(old_resp_props.keys())
        new_resp_keys = set(new_resp_props.keys())
        
        # D1: Response property removed
        for prop in old_resp_keys - new_resp_keys:
            tags = []
            if has_pagination_tag(prop):
                tags.append("pagination")
            changes.append(Change(
                kind=ChangeKind.response_prop_removed,
                severity=SEVERITY_MAP[ChangeKind.response_prop_removed],
                op=op_key,
                location=f"response {old_op.response_code or '2xx'} {prop}",
                old=prop,
                new=None,
                approx=old_resp_props[prop].approx,
                tags=tags
            ))
        
        # D2: Response property type changed (R4: skip if either side is "unknown")
        for prop in old_resp_keys & new_resp_keys:
            old_type = old_resp_props[prop].type
            new_type = new_resp_props[prop].type
            tags = []
            if has_pagination_tag(prop):
                tags.append("pagination")
            
            if old_type != new_type:
                if old_type == "unknown" or new_type == "unknown":
                    # Count but do not report
                    skipped_unknown_type_count += 1
                else:
                    changes.append(Change(
                        kind=ChangeKind.response_prop_type_changed,
                        severity=SEVERITY_MAP[ChangeKind.response_prop_type_changed],
                        op=op_key,
                        location=f"response {old_op.response_code or '2xx'} {prop}",
                        old=old_type,
                        new=new_type,
                        approx=old_resp_props[prop].approx or new_resp_props[prop].approx,
                        tags=tags
                    ))
        
        # D3: Response enum value removed/added
        for prop in old_resp_keys & new_resp_keys:
            old_info = old_resp_props[prop]
            new_info = new_resp_props[prop]
            tags = []
            if has_pagination_tag(prop):
                tags.append("pagination")
            
            if old_info.enum and new_info.enum:
                old_set = set(old_info.enum)
                new_set = set(new_info.enum)
                removed_vals = old_set - new_set
                added_vals = new_set - old_set
                
                if removed_vals:
                    changes.append(Change(
                        kind=ChangeKind.response_enum_value_removed,
                        severity=SEVERITY_MAP[ChangeKind.response_enum_value_removed],
                        op=op_key,
                        location=f"response {old_op.response_code or '2xx'} {prop}",
                        old=sorted(removed_vals),
                        new=None,
                        approx=old_info.approx or new_info.approx,
                        tags=tags
                    ))
                
                if added_vals:
                    changes.append(Change(
                        kind=ChangeKind.response_enum_value_added,
                        severity=SEVERITY_MAP[ChangeKind.response_enum_value_added],
                        op=op_key,
                        location=f"response {old_op.response_code or '2xx'} {prop}",
                        old=None,
                        new=sorted(added_vals),
                        approx=old_info.approx or new_info.approx,
                        tags=tags
                    ))
            
            # Nullable change
            if not old_info.nullable and new_info.nullable:
                changes.append(Change(
                    kind=ChangeKind.response_prop_became_nullable,
                    severity=SEVERITY_MAP[ChangeKind.response_prop_became_nullable],
                    op=op_key,
                    location=f"response {old_op.response_code or '2xx'} {prop}",
                    old=False,
                    new=True,
                    approx=old_info.approx or new_info.approx,
                    tags=tags
                ))
        
        # Property added (info)
        for prop in new_resp_keys - old_resp_keys:
            tags = []
            if has_pagination_tag(prop):
                tags.append("pagination")
            changes.append(Change(
                kind=ChangeKind.response_prop_added,
                severity=SEVERITY_MAP[ChangeKind.response_prop_added],
                op=op_key,
                location=f"response {new_op.response_code or '2xx'} {prop}",
                old=None,
                new=prop,
                approx=new_resp_props[prop].approx,
                tags=tags
            ))
        
        # E: Security changes
        old_sec_json = json.dumps(old_op.security, sort_keys=True)
        new_sec_json = json.dumps(new_op.security, sort_keys=True)
        if old_sec_json != new_sec_json:
            changes.append(Change(
                kind=ChangeKind.security_changed,
                severity=SEVERITY_MAP[ChangeKind.security_changed],
                op=op_key,
                location="security",
                old=old_op.security,
                new=new_op.security,
                tags=[]
            ))
    
    # E: Global securitySchemes changes
    old_schemes_json = json.dumps(old_spec.security_schemes, sort_keys=True)
    new_schemes_json = json.dumps(new_spec.security_schemes, sort_keys=True)
    if old_schemes_json != new_schemes_json:
        # Pick a representative op (first common op or just use a placeholder)
        representative_op = sorted(old_keys & new_keys)[0] if (old_keys & new_keys) else "GLOBAL"
        changes.append(Change(
            kind=ChangeKind.security_changed,
            severity=SEVERITY_MAP[ChangeKind.security_changed],
            op=representative_op,
            location="securitySchemes",
            old=old_spec.security_schemes,
            new=new_spec.security_schemes,
            tags=[]
        ))
    
    return ChangeSet(
        changes=changes,
        old_stats=SpecStats(**old_spec.stats),
        new_stats=SpecStats(**new_spec.stats),
        skipped_unknown_type_count=skipped_unknown_type_count
    )
