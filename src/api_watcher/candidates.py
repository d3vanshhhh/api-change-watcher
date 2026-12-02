# -*- coding: utf-8 -*-
"""Deterministic candidate generation for violation fixes."""

import difflib
from typing import Optional
from pydantic import BaseModel, Field

from .verifier import Violation
from .spec_loader import LoadedSpec
from .differ import has_pagination_tag


class Candidate(BaseModel, extra="forbid"):
    """A candidate fix for a violation."""
    id: str = Field(..., description="Candidate ID (c1, c2, ...)")
    fix_kind: str = Field(..., description="replace_field_path|map_enum_value|replace_param|update_pagination")
    value: str = Field(..., description="New value to use")
    old_value: str = Field(default="", description="Old value being replaced")
    style: Optional[str] = Field(None, description="For update_pagination: new style")
    similarity: float = Field(..., description="Similarity score 0.0-1.0")
    basis: str = Field(..., description="Basis for candidate")
    note: str = Field(default="", description="Additional note")


def candidates_for(
    violation: Violation,
    old_spec: LoadedSpec,
    new_spec: LoadedSpec
) -> list[Candidate]:
    """
    Generate deterministic candidates for a violation (max 5).
    
    Uses violation.op and violation.path directly (no heuristic operation lookup).
    
    Returns candidates ranked by similarity (highest first).
    """
    candidates = []
    candidate_id = 0
    
    # No candidates for these kinds
    if violation.kind in ("op_missing", "required_param_unsupplied", "auth_scheme_missing", 
                          "param_undeclared", "enum_unhandled"):
        return []
    
    op_key = violation.op
    if not op_key or op_key not in old_spec.operations or op_key not in new_spec.operations:
        return []
    
    old_op = old_spec.operations[op_key]
    new_op = new_spec.operations[op_key]
    
    # type_mismatch on a column
    if violation.kind == "type_mismatch" and violation.element_type == "column":
        old_path = violation.path
        if old_path in new_op.response_props:
            new_prop = new_op.response_props[old_path]
            # Check if the node became an object
            if new_prop.type == "object":
                # basis "descend": every DIRECT child path whose type equals violation.declared_type
                for child_path, child_prop in new_op.response_props.items():
                    if child_path.startswith(old_path + ".") and child_path.count(".", len(old_path) + 1) == 0:
                        # Direct child
                        if child_prop.type == violation.declared_type:
                            candidate_id += 1
                            candidates.append(Candidate(
                                id=f"c{candidate_id}",
                                fix_kind="replace_field_path",
                                value=child_path,
                                similarity=1.0,
                                basis="descend",
                                note=f"{old_path} became object with {child_path}"
                            ))
    
    # path_missing on a column
    elif violation.kind == "path_missing" and violation.element_type == "column":
        old_path = violation.path
        
        # Collect old and new props
        old_props = set(old_op.response_props.keys())
        new_props_dict = new_op.response_props
        
        # basis "move": added props (in new op, not in old op) with the same type and identical last segment
        last_seg_old = old_path.split(".")[-1].replace("[]", "")
        for new_path, new_prop in new_props_dict.items():
            if new_path not in old_props:
                # Added property
                last_seg_new = new_path.split(".")[-1].replace("[]", "")
                if last_seg_new == last_seg_old:
                    # Check type match if we can determine it
                    old_type = None
                    if old_path in old_op.response_props:
                        old_type = old_op.response_props[old_path].type
                    
                    if old_type is None or new_prop.type == old_type:
                        candidate_id += 1
                        candidates.append(Candidate(
                            id=f"c{candidate_id}",
                            fix_kind="replace_field_path",
                            value=new_path,
                            similarity=1.0,
                            basis="move",
                            note=f"Same last segment, added in new spec"
                        ))
        
        # basis "rename": added props under the SAME parent with the same type and last-segment difflib ratio >= 0.8
        old_parent = ".".join(old_path.rsplit(".", 1)[:-1]) if "." in old_path else ""
        for new_path, new_prop in new_props_dict.items():
            if new_path not in old_props:
                new_parent = ".".join(new_path.rsplit(".", 1)[:-1]) if "." in new_path else ""
                if new_parent == old_parent:
                    last_seg_new = new_path.split(".")[-1].replace("[]", "")
                    sim = difflib.SequenceMatcher(None, last_seg_old, last_seg_new).ratio()
                    if sim >= 0.8:
                        # Check type
                        old_type = None
                        if old_path in old_op.response_props:
                            old_type = old_op.response_props[old_path].type
                        
                        if old_type is None or new_prop.type == old_type:
                            candidate_id += 1
                            candidates.append(Candidate(
                                id=f"c{candidate_id}",
                                fix_kind="replace_field_path",
                                value=new_path,
                                similarity=sim,
                                basis="rename",
                                note=f"Same parent, similar name"
                            ))
    
    # enum_stale (one stale value)
    elif violation.kind == "enum_stale" and violation.element_type == "enum":
        enum_path = violation.path
        if enum_path in new_op.response_props and violation.stale_values:
            stale_val = violation.stale_values[0]
            new_enum = new_op.response_props[enum_path].enum
            
            # Find values in new spec that are NOT in manifest known_values
            if new_enum:
                # We need manifest known_values
                # stale_val is what's in manifest but NOT in new spec
                # We want to find similar values in new spec that are NOT in manifest
                
                # Get old enum to determine manifest known values
                old_enum_prop = old_op.response_props.get(enum_path)
                if old_enum_prop and old_enum_prop.enum:
                    # Assume manifest known_values = old spec enum values (approximation)
                    # Actually, we need the MANIFEST's known_values, not the old spec
                    # The stale value IS in the manifest, so manifest contains at least stale_val
                    # Find added values in the new spec (not in old spec)
                    new_set = set(new_enum)
                    old_set = set(old_enum_prop.enum)
                    added_vals = new_set - old_set
                    
                    # Match stale value with added values by similarity
                    for added_val in added_vals:
                        sim = difflib.SequenceMatcher(None, str(stale_val), str(added_val)).ratio()
                        if sim >= 0.8:
                            candidate_id += 1
                            candidates.append(Candidate(
                                id=f"c{candidate_id}",
                                fix_kind="map_enum_value",
                                value=str(added_val),
                                old_value=str(stale_val),
                                similarity=sim,
                                basis="enum_similarity",
                                note=f"{stale_val} -> {added_val}"
                            ))
    
    # param_missing or pagination_param_missing
    elif violation.kind in ("param_missing", "pagination_param_missing"):
        param_name = violation.element
        
        # Find added query params
        old_params = {p.name for p in old_op.parameters if p.location == "query"}
        new_params_dict = {p.name: p for p in new_op.parameters if p.location == "query"}
        
        for np_name, np in new_params_dict.items():
            if np_name not in old_params:
                # Added param
                sim = difflib.SequenceMatcher(None, param_name, np_name).ratio()
                if sim >= 0.8:
                    candidate_id += 1
                    candidates.append(Candidate(
                        id=f"c{candidate_id}",
                        fix_kind="replace_param",
                        value=np_name,
                        similarity=sim,
                        basis="param_similarity",
                        note=f"Similar to {param_name}"
                    ))
    
    # pagination_path_missing
    elif violation.kind == "pagination_path_missing":
        path = violation.path
        
        # (a) Longest ANCESTOR of violation.path that exists in the new op with type "string"
        path_parts = path.split(".")
        for i in range(len(path_parts), 0, -1):
            ancestor = ".".join(path_parts[:i])
            if ancestor in new_op.response_props:
                if new_op.response_props[ancestor].type == "string":
                    candidate_id += 1
                    candidates.append(Candidate(
                        id=f"c{candidate_id}",
                        fix_kind="update_pagination",
                        value=ancestor,
                        style="link",
                        similarity=1.0,
                        basis="pagination_parent",
                        note=f"Ancestor {ancestor} is now string"
                    ))
                    break
        
        # (b) Other string-typed response paths whose segments are pagination-tagged (max 3)
        count = 0
        for new_path, new_prop in new_op.response_props.items():
            if new_prop.type == "string" and new_path != path:
                if has_pagination_tag(new_path):
                    sim = difflib.SequenceMatcher(None, path, new_path).ratio()
                    candidate_id += 1
                    candidates.append(Candidate(
                        id=f"c{candidate_id}",
                        fix_kind="update_pagination",
                        value=new_path,
                        style="link",
                        similarity=sim,
                        basis="pagination_alt",
                        note=f"Alternative pagination path"
                    ))
                    count += 1
                    if count >= 3:
                        break
    
    # Dedupe by (fix_kind, value)
    seen = set()
    deduped = []
    for c in candidates:
        key = (c.fix_kind, c.value)
        if key not in seen:
            seen.add(key)
            deduped.append(c)
    
    # Sort by similarity desc, limit to 5
    deduped.sort(key=lambda c: c.similarity, reverse=True)
    return deduped[:5]
