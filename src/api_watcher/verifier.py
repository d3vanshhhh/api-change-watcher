# -*- coding: utf-8 -*-
"""Deterministic verification of manifests against loaded specs."""

from typing import Optional
from pydantic import BaseModel, Field
from .manifest import Manifest
from .spec_loader import LoadedSpec


class Violation(BaseModel, extra="forbid"):
    """A single verification violation."""
    id: str = Field(..., description="Unique stable violation ID")
    stream: str = Field(..., description="Stream name")
    element_type: str = Field(..., description="operation|param|column|enum|pagination|auth")
    element: str = Field(..., description="Element identifier")
    kind: str = Field(..., description="Violation kind")
    severity: str = Field(..., description="blocking|warn")
    detail: str = Field(..., description="Human-readable detail")
    approx: bool = Field(default=False, description="True if involves approx node")
    op: str = Field(default="", description="Stream operation key")
    path: str = Field(default="", description="Manifest path being checked")
    stale_values: list[str] = Field(default_factory=list, description="Stale enum values")
    declared_type: str = Field(default="", description="Type declared in manifest")
    spec_type: str = Field(default="", description="Type in spec")
    
    @property
    def key(self) -> str:
        """Stable key for deduplication (not the id)."""
        import hashlib
        key_parts = [self.stream, self.element_type, self.element, self.kind] + self.stale_values
        key_str = "|".join(key_parts)
        return key_str


def _make_violation_id(stream: str, element_type: str, element: str, kind: str, stale_values: Optional[list[str]] = None) -> str:
    """Generate stable violation ID."""
    import hashlib
    if stale_values is None:
        stale_values = []
    key_parts = [stream, element_type, element, kind] + stale_values
    key_str = "|".join(key_parts)
    hash_hex = hashlib.sha256(key_str.encode('utf-8')).hexdigest()[:8]
    return f"v-{hash_hex}"


def verify(manifest: Manifest, loaded_spec: LoadedSpec) -> list[Violation]:
    """
    Verify a manifest against a spec and return violations.
    
    Returns list of Violation objects ordered by stream, then severity (blocking first).
    """
    violations = []
    
    # Check auth scheme (V6)
    auth_valid = False
    if manifest.auth.scheme in ("bearer", "oauth2"):
        # Check securitySchemes
        for scheme_name, scheme_def in loaded_spec.security_schemes.items():
            if isinstance(scheme_def, dict):
                scheme_type = scheme_def.get("type", "")
                if scheme_type == "http" and scheme_def.get("scheme") == "bearer":
                    auth_valid = True
                    break
                if scheme_type == "oauth2":
                    auth_valid = True
                    break
    
    if not auth_valid:
        violations.append(Violation(
            id=_make_violation_id("GLOBAL", "auth", manifest.auth.scheme, "auth_scheme_missing"),
            stream="GLOBAL",
            element_type="auth",
            element=manifest.auth.scheme,
            kind="auth_scheme_missing",
            severity="blocking",
            detail=f"Auth scheme '{manifest.auth.scheme}' not found in securitySchemes",
            op="",
            path=""
        ))
    
    # Check each stream
    for stream in manifest.streams:
        op_key = stream.op
        
        # V1: Operation exists
        if op_key not in loaded_spec.operations:
            violations.append(Violation(
                id=_make_violation_id(stream.name, "operation", op_key, "op_missing"),
                stream=stream.name,
                element_type="operation",
                element=op_key,
                kind="op_missing",
                severity="blocking",
                detail=f"Operation {op_key} not found in spec",
                op=op_key,
                path=""
            ))
            continue  # Skip further checks for this stream
        
        op = loaded_spec.operations[op_key]
        
        # Build set of declared query params
        declared_params = {p.name for p in op.parameters if p.location == "query"}
        
        # Build set of required non-path, non-header params
        required_params = {
            p.name for p in op.parameters 
            if p.required and p.location not in ("path", "header")
        }
        
        # V2: Params (with undeclared_params handling per AMEND-2)
        undeclared = set(stream.undeclared_params)
        
        for param in stream.params:
            if param in undeclared:
                # Undeclared param: emit param_undeclared (warn) ONLY if not declared in spec
                if param not in declared_params:
                    violations.append(Violation(
                        id=_make_violation_id(stream.name, "param", param, "param_undeclared"),
                        stream=stream.name,
                        element_type="param",
                        element=param,
                        kind="param_undeclared",
                        severity="warn",
                        detail=f"Param '{param}' sent by connector but not declared in spec",
                        op=op_key,
                        path=""
                    ))
            else:
                # Declared param: must exist
                if param not in declared_params:
                    violations.append(Violation(
                        id=_make_violation_id(stream.name, "param", param, "param_missing"),
                        stream=stream.name,
                        element_type="param",
                        element=param,
                        kind="param_missing",
                        severity="blocking",
                        detail=f"Param '{param}' not found as query param on {op_key}",
                        op=op_key,
                        path=""
                    ))
        
        # Check required params are supplied
        for req_param in required_params:
            if req_param not in stream.params and req_param not in undeclared:
                violations.append(Violation(
                    id=_make_violation_id(stream.name, "param", req_param, "required_param_unsupplied"),
                    stream=stream.name,
                    element_type="param",
                    element=req_param,
                    kind="required_param_unsupplied",
                    severity="blocking",
                    detail=f"Required param '{req_param}' not in stream params",
                    op=op_key,
                    path=""
                ))
        
        # V3: records_path and columns
        if stream.records_path not in op.response_props:
            violations.append(Violation(
                id=_make_violation_id(stream.name, "column", stream.records_path, "path_missing"),
                stream=stream.name,
                element_type="column",
                element=stream.records_path,
                kind="path_missing",
                severity="blocking",
                detail=f"records_path '{stream.records_path}' not found in response",
                op=op_key,
                path=stream.records_path
            ))
        
        for col in stream.columns:
            if col.path not in op.response_props:
                violations.append(Violation(
                    id=_make_violation_id(stream.name, "column", col.name, "path_missing"),
                    stream=stream.name,
                    element_type="column",
                    element=col.name,
                    kind="path_missing",
                    severity="blocking",
                    detail=f"Column path '{col.path}' not found in response",
                    approx=False,
                    op=op_key,
                    path=col.path
                ))
            else:
                prop = op.response_props[col.path]
                # Type check: declared type must equal spec type, except integer accepted for number
                spec_type = prop.type
                if col.type != spec_type:
                    if not (col.type == "integer" and spec_type == "number"):
                        violations.append(Violation(
                            id=_make_violation_id(stream.name, "column", col.name, "type_mismatch"),
                            stream=stream.name,
                            element_type="column",
                            element=col.name,
                            kind="type_mismatch",
                            severity="blocking",
                            detail=f"Column '{col.name}' type mismatch: manifest={col.type}, spec={spec_type}",
                            approx=prop.approx,
                            op=op_key,
                            path=col.path,
                            declared_type=col.type,
                            spec_type=spec_type
                        ))
        
        # V4: Enums
        for enum_decl in stream.enums:
            if enum_decl.path not in op.response_props:
                violations.append(Violation(
                    id=_make_violation_id(stream.name, "enum", enum_decl.path, "path_missing"),
                    stream=stream.name,
                    element_type="enum",
                    element=enum_decl.path,
                    kind="path_missing",
                    severity="blocking",
                    detail=f"Enum path '{enum_decl.path}' not found in response",
                    op=op_key,
                    path=enum_decl.path
                ))
                continue
            
            prop = op.response_props[enum_decl.path]
            if not prop.enum:
                # Spec has no enum values (removed?)
                violations.append(Violation(
                    id=_make_violation_id(stream.name, "enum", enum_decl.path, "enum_stale"),
                    stream=stream.name,
                    element_type="enum",
                    element=enum_decl.path,
                    kind="enum_stale",
                    severity="blocking",
                    detail=f"Enum values in manifest but spec has no enum",
                    approx=prop.approx,
                    op=op_key,
                    path=enum_decl.path
                ))
                continue
            
            spec_values = set(prop.enum)
            known_values = set(enum_decl.known_values)
            
            # Stale values (in manifest but not in spec) => blocking
            # ONE violation PER stale value
            stale = known_values - spec_values
            for stale_val in stale:
                violations.append(Violation(
                    id=_make_violation_id(stream.name, "enum", enum_decl.path, "enum_stale", [stale_val]),
                    stream=stream.name,
                    element_type="enum",
                    element=enum_decl.path,
                    kind="enum_stale",
                    severity="blocking",
                    detail=f"Enum value '{stale_val}' in manifest not in spec",
                    approx=prop.approx,
                    op=op_key,
                    path=enum_decl.path,
                    stale_values=[stale_val]
                ))
            
            # Unhandled values (in spec but not in manifest) => warn
            unhandled = spec_values - known_values
            if unhandled:
                violations.append(Violation(
                    id=_make_violation_id(stream.name, "enum", enum_decl.path, "enum_unhandled"),
                    stream=stream.name,
                    element_type="enum",
                    element=enum_decl.path,
                    kind="enum_unhandled",
                    severity="warn",
                    detail=f"Enum values in spec not in manifest: {sorted(unhandled)}",
                    approx=prop.approx,
                    op=op_key,
                    path=enum_decl.path
                ))
        
        # V5: Pagination (with undeclared_params handling per AMEND-2)
        pag = stream.pagination
        if pag.style in ("cursor", "scroll"):
            req_param = pag.request_param
            if req_param:
                # Check if declared or undeclared
                if req_param not in undeclared and req_param not in declared_params:
                    violations.append(Violation(
                        id=_make_violation_id(stream.name, "pagination", req_param, "pagination_param_missing"),
                        stream=stream.name,
                        element_type="pagination",
                        element=req_param,
                        kind="pagination_param_missing",
                        severity="blocking",
                        detail=f"Pagination request_param '{req_param}' not found as query param",
                        op=op_key,
                        path=""
                    ))
            
            if pag.response_path:
                if pag.response_path not in op.response_props:
                    violations.append(Violation(
                        id=_make_violation_id(stream.name, "pagination", pag.response_path, "pagination_path_missing"),
                        stream=stream.name,
                        element_type="pagination",
                        element=pag.response_path,
                        kind="pagination_path_missing",
                        severity="blocking",
                        detail=f"Pagination response_path '{pag.response_path}' not found in response",
                        op=op_key,
                        path=pag.response_path
                    ))
        
        elif pag.style == "link":
            if pag.response_path:
                if pag.response_path not in op.response_props:
                    violations.append(Violation(
                        id=_make_violation_id(stream.name, "pagination", pag.response_path, "pagination_path_missing"),
                        stream=stream.name,
                        element_type="pagination",
                        element=pag.response_path,
                        kind="pagination_path_missing",
                        severity="blocking",
                        detail=f"Pagination link response_path '{pag.response_path}' not found",
                        op=op_key,
                        path=pag.response_path
                    ))
                else:
                    prop = op.response_props[pag.response_path]
                    if prop.type != "string":
                        violations.append(Violation(
                            id=_make_violation_id(stream.name, "pagination", pag.response_path, "pagination_path_missing"),
                            stream=stream.name,
                            element_type="pagination",
                            element=pag.response_path,
                            kind="pagination_path_missing",
                            severity="blocking",
                            detail=f"Pagination link response_path must be string, got {prop.type}",
                            op=op_key,
                            path=pag.response_path
                        ))
    
    # Sort: by stream name, then blocking before warn
    violations.sort(key=lambda v: (v.stream, 0 if v.severity == "blocking" else 1, v.id))
    
    return violations


class ProposalCheck(BaseModel, extra="forbid"):
    """Result of checking a fix proposal."""
    passed: bool = Field(..., description="True if proposal resolves without introducing blocking violations")
    resolved: bool = Field(..., description="True if the specific violation is no longer present")
    introduced: list[str] = Field(default_factory=list, description="New blocking violation keys introduced")
    reason: str = Field(..., description="Human-readable reason")


def check_proposal(
    manifest: Manifest,
    violation: Violation,
    proposal: "FixProposal",  # noqa: F821
    new_spec: LoadedSpec,
    baseline_keys: set[str]
) -> ProposalCheck:
    """
    Check if a proposal resolves the violation without introducing new blocking violations.
    
    Args:
        manifest: Original manifest
        violation: The violation being fixed
        proposal: The proposed fix
        new_spec: The new spec to verify against
        baseline_keys: Set of blocking violation keys from the ORIGINAL manifest against new_spec
    
    Returns:
        ProposalCheck with passed, resolved, introduced, and reason
    """
    from .policy import apply_fix
    from copy import deepcopy
    
    # Apply the fix to a copy
    patched = apply_fix(deepcopy(manifest), violation, proposal)
    
    # Verify the patched manifest
    after_violations = verify(patched, new_spec)
    
    # Check if the specific violation is resolved
    resolved = violation.key not in {v.key for v in after_violations}
    
    # Find NEW blocking violations (not in baseline)
    after_blocking_keys = {v.key for v in after_violations if v.severity == "blocking"}
    introduced = [k for k in after_blocking_keys if k not in baseline_keys]
    
    passed = resolved and not introduced
    
    if passed:
        reason = "Proposal resolves violation without introducing new blocking violations"
    elif not resolved:
        reason = "Violation still present after applying fix"
    elif introduced:
        reason = f"Introduced {len(introduced)} new blocking violation(s)"
    else:
        reason = "Unknown"
    
    return ProposalCheck(
        passed=passed,
        resolved=resolved,
        introduced=introduced,
        reason=reason
    )
