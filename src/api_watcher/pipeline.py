# -*- coding: utf-8 -*-
"""Analysis pipeline: manifest verification and LLM-assisted fixes."""

from typing import Optional
from pathlib import Path
from pydantic import BaseModel, Field
from copy import deepcopy

from .spec_loader import load_spec, LoadedSpec
from .manifest import load_manifest, dump_manifest, Manifest
from .verifier import verify, check_proposal, Violation, ProposalCheck
from .differ import diff
from .candidates import candidates_for, Candidate
from .policy import FixProposal, classify, ClassificationResult, apply_fix
from .llm.chain import build_chain, propose, AuditEntry

LLM_CAP = 8


class InScopeCounts(BaseModel, extra="forbid"):
    """In-scope change counts."""
    breaking: int = 0
    warn: int = 0
    info: int = 0
    total: int = 0


class ImpactReport(BaseModel, extra="forbid"):
    """Complete analysis report."""
    pair: str = Field(..., description="old_version -> new_version")
    manifest_hash: str = Field(..., description="SHA256 of original manifest")
    in_scope_change_counts: InScopeCounts = Field(default_factory=InScopeCounts, description="Change counts for in-scope ops")
    baseline_blocking: list[Violation] = Field(default_factory=list, description="Baseline blocking on old spec")
    findings: list["Finding"] = Field(default_factory=list, description="Blocking violations against new spec")
    warnings: list[Violation] = Field(default_factory=list, description="Non-blocking violations")
    summary: "Summary" = Field(..., description="Summary counts")
    manifest_before_yaml: str = Field(..., description="Original manifest YAML")
    manifest_after_yaml: str = Field(..., description="Manifest with auto-verified fixes applied")
    manifest_diff: str = Field(..., description="Unified diff of manifest changes")
    pruned_undeclared_params: list[str] = Field(default_factory=list, description="Undeclared params that were pruned because spec now declares them")
    providers_configured: list[str] = Field(default_factory=list, description="Configured provider names")
    providers_used: list[str] = Field(default_factory=list, description="Providers that generated accepted proposals")


class Finding(BaseModel, extra="forbid"):
    """A single finding with proposal and classification."""
    violation: Violation
    evidence: list[str] = Field(default_factory=list, description="Differ changes (max 3)")
    candidates: list[Candidate] = Field(default_factory=list)
    proposal: Optional[FixProposal] = None
    proposal_source: str = Field(default="none", description="llm:<provider>|deterministic_fallback|none")
    audit: list[AuditEntry] = Field(default_factory=list)
    check: Optional[ProposalCheck] = None
    status: str = Field(..., description="auto_verified|needs_review|cannot_fix")
    reason: str = Field(..., description="Classification reason")


class Summary(BaseModel, extra="forbid"):
    """Summary counts."""
    blocking: int = 0
    auto_verified: int = 0
    needs_review: int = 0
    cannot_fix: int = 0
    remaining_after_autofix: int = 0


def analyze(
    old_path: str,
    new_path: str,
    manifest_path: str,
    scope_path: str = "data/scope/intercom_read_ops.txt",
    use_llm: bool = False,
    simulate_bad_llm: bool = False
) -> ImpactReport:
    """
    Analyze manifest against old and new specs, optionally using LLM to propose fixes.
    
    Args:
        old_path: Path to old spec YAML
        new_path: Path to new spec YAML
        manifest_path: Path to manifest YAML
        scope_path: Path to scope file (for in_scope_change_counts)
        use_llm: If True, use LLM chain to propose fixes
        simulate_bad_llm: If True, use only MockBadProvider
    
    Returns:
        ImpactReport with findings and auto-verified fixes
    """
    import difflib
    from .manifest import manifest_hash
    
    # Load inputs
    old_spec = load_spec(old_path)
    new_spec = load_spec(new_path)
    manifest = load_manifest(manifest_path)
    
    # Compute versions
    old_version = Path(old_path).stem
    new_version = Path(new_path).stem
    pair = f"{old_version} -> {new_version}"
    
    # Load scope and compute in_scope_change_counts
    scope = set()
    if Path(scope_path).exists():
        with open(scope_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    scope.add(line)
    
    in_scope_changeset = diff(old_spec, new_spec, scope if scope else None)
    in_scope_counts = InScopeCounts()
    for change in in_scope_changeset.changes:
        if change.severity.value == "breaking":
            in_scope_counts.breaking += 1
        elif change.severity.value == "warn":
            in_scope_counts.warn += 1
        else:
            in_scope_counts.info += 1
    in_scope_counts.total = len(in_scope_changeset.changes)
    
    # Compute baseline blocking on old spec
    baseline_blocking = [v for v in verify(manifest, old_spec) if v.severity == "blocking"]
    
    # Verify against new spec
    all_violations = verify(manifest, new_spec)
    blocking_violations = [v for v in all_violations if v.severity == "blocking"]
    warnings = [v for v in all_violations if v.severity == "warn"]
    
    # Build chain
    chain = []
    if use_llm:
        chain = build_chain(simulate_bad=simulate_bad_llm)
    
    providers_configured = [p.name for p in chain]
    providers_used = []
    
    # Compute baseline keys for check_proposal
    baseline_keys = {v.key for v in blocking_violations}
    
    # Compute differ changeset (scope-less, for evidence matching)
    changeset = diff(old_spec, new_spec, scope=None)
    
    # Process each blocking violation
    findings = []
    llm_count = 0
    
    for violation in blocking_violations:
        # Generate candidates
        cands = candidates_for(violation, old_spec, new_spec)
        
        # Match evidence from changeset
        evidence = []
        for change in changeset.changes:
            if change.op == violation.op:
                # Check if change location matches violation path
                if violation.path and (violation.path in change.location or change.location.endswith(violation.path)):
                    # Build evidence string
                    old_val = change.old
                    new_val = change.new
                    
                    # Truncate lists
                    if isinstance(old_val, list) and len(old_val) > 3:
                        old_val = old_val[:3] + ["..."]
                    if isinstance(new_val, list) and len(new_val) > 3:
                        new_val = new_val[:3] + ["..."]
                    
                    evidence.append(f"{change.kind.value} {change.op} -> {change.location} ({old_val} -> {new_val})")
                    
                    if len(evidence) >= 3:
                        break
        
        proposal = None
        proposal_source = "none"
        audit = []
        check = None
        
        # ALWAYS call propose for every violation
        # When use_llm is False, chain is [] so deterministic fallback can run
        # When use_llm is True, only draft first LLM_CAP violations
        if use_llm and llm_count >= LLM_CAP:
            # Beyond cap: skip propose, set status and reason directly
            classification = classify(violation, None, cands, None)
            findings.append(Finding(
                violation=violation,
                evidence=evidence,
                candidates=cands,
                proposal=None,
                proposal_source="none",
                audit=[],
                check=None,
                status="needs_review",
                reason="not drafted (cap)"
            ))
        else:
            if use_llm:
                llm_count += 1
            
            proposal, proposal_source, audit = propose(violation, cands, new_spec, manifest, chain, baseline_keys)
            
            if proposal and proposal.decision == "apply":
                check = check_proposal(manifest, violation, proposal, new_spec, baseline_keys)
                
                # Track used providers
                if proposal_source.startswith("llm:"):
                    provider_name = proposal_source.split(":")[1]
                    if provider_name not in providers_used:
                        providers_used.append(provider_name)
            
            # Classify
            classification = classify(violation, proposal, cands, check)
            
            findings.append(Finding(
                violation=violation,
                evidence=evidence,
                candidates=cands,
                proposal=proposal,
                proposal_source=proposal_source,
                audit=audit,
                check=check,
                status=classification.status,
                reason=classification.reason
            ))
    
    # Apply all auto_verified fixes
    manifest_after = deepcopy(manifest)
    auto_verified_count = 0
    
    for finding in findings:
        if finding.status == "auto_verified" and finding.proposal:
            manifest_after = apply_fix(manifest_after, finding.violation, finding.proposal)
            auto_verified_count += 1
    
    # Set api_version
    manifest_after.api_version = new_version
    
    # Prune undeclared_params that are now declared
    pruned_undeclared_params = []
    for stream in manifest_after.streams:
        if stream.op in new_spec.operations:
            new_op = new_spec.operations[stream.op]
            declared_params = {p.name for p in new_op.parameters if p.location == "query"}
            
            pruned = []
            for param in stream.undeclared_params:
                if param in declared_params:
                    pruned.append(param)
                    pruned_undeclared_params.append(f"{stream.name}.{param}")
            
            # Remove pruned params from undeclared_params
            stream.undeclared_params = [p for p in stream.undeclared_params if p not in pruned]
    
    # Re-verify after fixes
    after_violations = verify(manifest_after, new_spec)
    remaining_blocking = sum(1 for v in after_violations if v.severity == "blocking")
    
    # Generate YAML diffs
    manifest_before_yaml = dump_manifest(manifest)
    manifest_after_yaml = dump_manifest(manifest_after)
    
    diff_lines = list(difflib.unified_diff(
        manifest_before_yaml.splitlines(keepends=True),
        manifest_after_yaml.splitlines(keepends=True),
        fromfile="before",
        tofile="after"
    ))
    manifest_diff = "".join(diff_lines)
    
    # Summary
    summary = Summary(
        blocking=len(blocking_violations),
        auto_verified=auto_verified_count,
        needs_review=sum(1 for f in findings if f.status == "needs_review"),
        cannot_fix=sum(1 for f in findings if f.status == "cannot_fix"),
        remaining_after_autofix=remaining_blocking
    )
    
    return ImpactReport(
        pair=pair,
        manifest_hash=manifest_hash(manifest),
        in_scope_change_counts=in_scope_counts,
        baseline_blocking=baseline_blocking,
        findings=findings,
        warnings=warnings,
        summary=summary,
        manifest_before_yaml=manifest_before_yaml,
        manifest_after_yaml=manifest_after_yaml,
        manifest_diff=manifest_diff,
        pruned_undeclared_params=pruned_undeclared_params,
        providers_configured=providers_configured,
        providers_used=providers_used
    )
