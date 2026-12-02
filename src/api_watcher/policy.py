# -*- coding: utf-8 -*-
"""Classification policy for fix proposals."""

from typing import Optional, Literal
from pydantic import BaseModel, Field, field_validator
from copy import deepcopy

from .verifier import Violation
from .candidates import Candidate
from .manifest import Manifest


class FixProposal(BaseModel, extra="forbid"):
    """A fix proposal from LLM or deterministic fallback."""
    decision: Literal["apply", "abstain"] = Field(..., description="apply|abstain")
    fix_kind: Literal["replace_field_path", "map_enum_value", "replace_param", "update_pagination", "none"] = Field(..., description="Fix kind")
    new_value: str = Field(default="", max_length=200, description="New value")
    new_style: Literal["", "cursor", "scroll", "link", "none"] = Field(default="", description="For update_pagination")
    confidence: Literal["high", "medium", "low"] = Field(default="high", description="Confidence level")
    rationale: str = Field(default="", max_length=400, description="Explanation")
    
    @field_validator("new_value", "fix_kind")
    @classmethod
    def validate_apply_requirements(cls, v, info):
        """Validate that apply decision requires non-none fix_kind and non-empty new_value."""
        # This runs per field, so we need to check in model_validator instead
        return v
    
    @field_validator("new_value")
    @classmethod
    def check_apply_decision(cls, v, info):
        """Check apply requirements."""
        data = info.data
        if data.get("decision") == "apply":
            if data.get("fix_kind") == "none":
                raise ValueError("decision=apply requires fix_kind != none")
            if not v:
                raise ValueError("decision=apply requires non-empty new_value")
        return v


class ClassificationResult(BaseModel, extra="forbid"):
    """Result of classifying a violation + proposal."""
    status: str = Field(..., description="auto_verified|needs_review|cannot_fix")
    reason: str = Field(..., description="Human-readable reason")


def apply_fix(manifest: Manifest, violation: Violation, proposal: FixProposal) -> Manifest:
    """
    Apply a fix proposal to a manifest, returning a new Manifest.
    
    Pure function: does not mutate input.
    """
    new_manifest = deepcopy(manifest)
    
    # Find the stream
    stream = next((s for s in new_manifest.streams if s.name == violation.stream), None)
    if not stream:
        return new_manifest  # No stream found, return unchanged
    
    fix_kind = proposal.fix_kind
    
    if fix_kind == "replace_field_path":
        # Update column path
        col = next((c for c in stream.columns if c.name == violation.element), None)
        if col:
            col.path = proposal.new_value
    
    elif fix_kind == "map_enum_value":
        # Update enum known_values: replace the stale value with new value
        enum_decl = next((e for e in stream.enums if e.path == violation.element), None)
        if enum_decl and violation.stale_values:
            old_val = violation.stale_values[0]
            if old_val in enum_decl.known_values:
                enum_decl.known_values = [
                    proposal.new_value if v == old_val else v 
                    for v in enum_decl.known_values
                ]
    
    elif fix_kind == "replace_param":
        # Replace param name in params list
        if violation.element in stream.params:
            idx = stream.params.index(violation.element)
            stream.params[idx] = proposal.new_value
        
        # Also update in undeclared_params if present
        if violation.element in stream.undeclared_params:
            idx = stream.undeclared_params.index(violation.element)
            stream.undeclared_params[idx] = proposal.new_value
        
        # Also update pagination request_param/page_size_param if they match
        if stream.pagination.request_param == violation.element:
            stream.pagination.request_param = proposal.new_value
        if stream.pagination.page_size_param == violation.element:
            stream.pagination.page_size_param = proposal.new_value
    
    elif fix_kind == "update_pagination":
        # Update pagination style and response_path
        if proposal.new_style:
            stream.pagination.style = proposal.new_style  # type: ignore
        if proposal.new_value:
            stream.pagination.response_path = proposal.new_value
        # When style is "link", set request_param to None
        if proposal.new_style == "link":
            stream.pagination.request_param = None
    
    return new_manifest


def classify(
    violation: Violation,
    proposal: Optional[FixProposal],
    candidates: list[Candidate],
    check: Optional["ProposalCheck"]  # noqa: F821
) -> ClassificationResult:
    """
    Classify a (violation, proposal, candidates, check) tuple.
    
    Args:
        violation: The violation being addressed
        proposal: LLM or deterministic proposal (None if no proposal)
        candidates: Deterministic candidates for this violation
        check: ProposalCheck result (None if no proposal or no check performed)
    
    Returns:
        ClassificationResult with status and reason
    """
    
    # cannot_fix: kinds with no candidates and no valid proposal
    if violation.kind in ("op_missing", "required_param_unsupplied", "auth_scheme_missing"):
        return ClassificationResult(
            status="cannot_fix",
            reason=f"No automated fix available for {violation.kind}"
        )
    
    # No proposal
    if proposal is None:
        if candidates:
            return ClassificationResult(
                status="needs_review",
                reason="No proposal generated but candidates exist"
            )
        else:
            return ClassificationResult(
                status="cannot_fix",
                reason="No proposal and no candidates"
            )
    
    # Proposal with abstain
    if proposal.decision == "abstain":
        return ClassificationResult(
            status="needs_review",
            reason="LLM chose to abstain"
        )
    
    # Proposal exists: decision = apply
    fix_kind = proposal.fix_kind
    
    # update_pagination always needs review
    if fix_kind == "update_pagination":
        return ClassificationResult(
            status="needs_review",
            reason="Pagination style changes require manual review"
        )
    
    # Approx nodes always need review
    if violation.approx:
        return ClassificationResult(
            status="needs_review",
            reason="Violation involves approximated (oneOf/anyOf) schema"
        )
    
    # Check failed
    if check and not check.passed:
        return ClassificationResult(
            status="needs_review",
            reason=check.reason
        )
    
    # Confidence low
    if proposal.confidence == "low":
        return ClassificationResult(
            status="needs_review",
            reason="LLM confidence is low"
        )
    
    # Check if proposal value matches any candidate value
    value_in_candidates = any(c.value == proposal.new_value for c in candidates)
    
    if not value_in_candidates:
        return ClassificationResult(
            status="needs_review",
            reason="Proposal value not in deterministic candidates"
        )
    
    # Ambiguous: 2 or more candidates
    if len(candidates) >= 2:
        return ClassificationResult(
            status="needs_review",
            reason="Ambiguous: multiple candidates exist"
        )
    
    # auto_verified ONLY IF: fix_kind in (replace_field_path, map_enum_value, replace_param)
    # AND len(candidates)==1 AND proposal.new_value == that candidate's value
    # AND check.passed AND not approx AND confidence != low
    if fix_kind in ("replace_field_path", "map_enum_value", "replace_param"):
        if len(candidates) == 1 and proposal.new_value == candidates[0].value:
            if check and check.passed and not violation.approx and proposal.confidence != "low":
                return ClassificationResult(
                    status="auto_verified",
                    reason=f"Single high-confidence candidate match (sim={candidates[0].similarity:.2f})"
                )
    
    # Default: needs review
    return ClassificationResult(
        status="needs_review",
        reason="Proposal requires manual verification"
    )
