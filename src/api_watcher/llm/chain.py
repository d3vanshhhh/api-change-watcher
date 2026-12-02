# -*- coding: utf-8 -*-
"""LLM chain: provider fallback, caching, audit trail."""

import hashlib
import json
import os
from typing import Optional, Any, Literal
from pydantic import BaseModel, Field, ValidationError
from dotenv import load_dotenv

from .schema import FIX_PROPOSAL_SCHEMA
from .providers import GroqProvider, GeminiProvider, MockBadProvider, ProviderError
from ..verifier import Violation, check_proposal
from ..candidates import Candidate
from ..spec_loader import LoadedSpec
from ..manifest import Manifest
from ..policy import FixProposal


class AuditEntry(BaseModel, extra="forbid"):
    """Audit entry for a provider attempt."""
    source: str = Field(..., description="Provider name or deterministic_fallback")
    model: str = Field(..., description="Model name")
    outcome: Literal["ok", "http_error", "bad_json", "schema_invalid", "verifier_rejected", "abstained"] = Field(..., description="Outcome")
    detail: str = Field(..., description="Details")


def build_chain(simulate_bad: bool = False) -> list:
    """
    Build LLM provider chain from environment.
    
    If simulate_bad is True, return only MockBadProvider.
    
    Returns list of configured providers in order specified by LLM_PROVIDER_ORDER.
    Empty list if no keys present.
    """
    if simulate_bad:
        return [MockBadProvider()]
    
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    groq_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b").strip()
    gemini_model = os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest").strip()
    provider_order = os.getenv("LLM_PROVIDER_ORDER", "groq,gemini").strip()
    
    configured = {}
    if groq_key:
        configured["groq"] = GroqProvider(groq_key, groq_model)
    if gemini_key:
        configured["gemini"] = GeminiProvider(gemini_key, gemini_model)
    
    # Build chain in order
    chain = []
    for name in provider_order.split(","):
        name = name.strip()
        if name in configured:
            chain.append(configured[name])
    
    return chain


def build_prompt(violation: Violation, candidates: list[Candidate]) -> str:
    """
    Build prompt for LLM (identifiers only, no free text from spec).
    """
    prompt = f"""You are fixing an API connector manifest violation.

Stream: {violation.stream}
Operation: {violation.op}
Violation: {violation.kind}
Element: {violation.element}
Element Type: {violation.element_type}
Severity: {violation.severity}
Path: {violation.path}
Detail: {violation.detail}
"""
    
    if violation.stale_values:
        prompt += f"Stale values: {violation.stale_values}\n"
    if violation.declared_type:
        prompt += f"Declared type: {violation.declared_type}\n"
    if violation.spec_type:
        prompt += f"Spec type: {violation.spec_type}\n"
    
    prompt += "\nCandidates (deterministic):\n"
    
    for c in candidates:
        prompt += f"  - {c.id}: {c.fix_kind} = '{c.value}' (similarity={c.similarity:.2f}, basis={c.basis})\n"
    
    if not candidates:
        prompt += "  (none)\n"
    
    prompt += """
Instructions:
- Analyze the violation and candidates
- Propose a fix with decision (apply|abstain), fix_kind, new_value, new_style, confidence, rationale
- If you cannot confidently fix it, decision=abstain
- new_value must be an identifier/path that exists in the new spec
- Rationale max 400 chars

Respond with JSON matching the schema."""
    
    return prompt


# Per-process cache
_PROPOSAL_CACHE: dict[str, tuple[Optional[FixProposal], str, list[AuditEntry]]] = {}


def propose(
    violation: Violation,
    candidates: list[Candidate],
    new_spec: LoadedSpec,
    manifest: Manifest,
    chain: list,
    baseline_keys: set[str]
) -> tuple[Optional[FixProposal], str, list[AuditEntry]]:
    """
    Propose a fix for a violation using the LLM chain.
    
    Returns:
        (proposal, proposal_source, audit_trail)
        proposal is None if all providers fail or abstain
        proposal_source is "llm:<provider>", "deterministic_fallback", or "none"
    """
    # Build cache key
    cache_key_data = {
        "violation_key": violation.key,
        "candidate_values": [c.value for c in candidates],
        "chain_names": [p.name for p in chain]
    }
    cache_key = hashlib.sha256(json.dumps(cache_key_data, sort_keys=True).encode()).hexdigest()
    
    if cache_key in _PROPOSAL_CACHE:
        return _PROPOSAL_CACHE[cache_key]
    
    # Build context for MockBadProvider
    context = {
        "kind": violation.kind,
        "candidate_values": [c.value for c in candidates],
        "fix_kind_hint": candidates[0].fix_kind if candidates else ""
    }
    
    # Build prompt
    prompt = build_prompt(violation, candidates)
    
    audit: list[AuditEntry] = []
    
    # Try each provider
    for provider in chain:
        for attempt in range(2):  # Up to 2 attempts per provider
            try:
                raw_response = provider.generate(prompt, FIX_PROPOSAL_SCHEMA, context)
                
                # Validate with Pydantic
                proposal = FixProposal(**raw_response)
                
                # Check if it's a valid abstain
                if proposal.decision == "abstain":
                    audit.append(AuditEntry(
                        source=provider.name,
                        model=provider.model if hasattr(provider, "model") else provider.name,
                        outcome="abstained",
                        detail="LLM chose to abstain"
                    ))
                    result = (None, "none", audit)
                    _PROPOSAL_CACHE[cache_key] = result
                    return result
                
                # Verify the proposal
                check = check_proposal(manifest, violation, proposal, new_spec, baseline_keys)
                
                if check.passed:
                    # Success
                    audit.append(AuditEntry(
                        source=provider.name,
                        model=provider.model if hasattr(provider, "model") else provider.name,
                        outcome="ok",
                        detail="Proposal passed verification"
                    ))
                    result = (proposal, f"llm:{provider.name}", audit)
                    _PROPOSAL_CACHE[cache_key] = result
                    return result
                else:
                    # Verifier rejected
                    if attempt == 0:
                        # Retry with error feedback
                        prompt += f"\n\nPrevious attempt failed verification: {check.reason}. Try again."
                    else:
                        # Both attempts failed
                        audit.append(AuditEntry(
                            source=provider.name,
                            model=provider.model if hasattr(provider, "model") else provider.name,
                            outcome="verifier_rejected",
                            detail=f"Proposal failed verification after 2 attempts: {check.reason}"
                        ))
                        break  # Move to next provider
            
            except ValidationError as e:
                if attempt == 0:
                    prompt += f"\n\nPrevious attempt had schema validation error: {str(e)[:100]}. Try again."
                else:
                    audit.append(AuditEntry(
                        source=provider.name,
                        model=provider.model if hasattr(provider, "model") else provider.name,
                        outcome="schema_invalid",
                        detail=f"Schema validation failed: {str(e)[:100]}"
                    ))
                    break
            
            except ProviderError as e:
                error_str = str(e)
                # Redact any potential secrets
                for key_var in ["GROQ_API_KEY", "GEMINI_API_KEY"]:
                    key_val = os.getenv(key_var, "")
                    if key_val:
                        error_str = error_str.replace(key_val, "[REDACTED]")
                
                # Classify error type
                outcome = "http_error"
                if any(keyword in error_str for keyword in ["timeout", "connect", "ConnectError", "TimeoutException"]):
                    outcome = "http_error"
                elif "HTTP" in error_str:
                    outcome = "http_error"
                elif any(keyword in error_str for keyword in ["JSON", "json", "structure", "KeyError"]):
                    outcome = "bad_json"
                
                audit.append(AuditEntry(
                    source=provider.name,
                    model=provider.model if hasattr(provider, "model") else provider.name,
                    outcome=outcome,
                    detail=error_str[:200]
                ))
                break  # Provider failed, move to next
    
    # All providers failed: try deterministic fallback
    if len(candidates) == 1:
        fallback = candidates[0]
        # Only use if not update_pagination and high similarity
        if fallback.similarity >= 0.8 and fallback.fix_kind != "update_pagination":
            fallback_proposal = FixProposal(
                decision="apply",
                fix_kind=fallback.fix_kind,  # type: ignore
                new_value=fallback.value,
                new_style="",
                confidence="medium",
                rationale=f"Deterministic fallback: {fallback.basis}"
            )
            
            # Check the fallback proposal
            check = check_proposal(manifest, violation, fallback_proposal, new_spec, baseline_keys)
            
            if check.passed:
                audit.append(AuditEntry(
                    source="deterministic_fallback",
                    model="N/A",
                    outcome="ok",
                    detail=f"Used single high-similarity candidate (sim={fallback.similarity:.2f})"
                ))
                result = (fallback_proposal, "deterministic_fallback", audit)
                _PROPOSAL_CACHE[cache_key] = result
                return result
    
    # No proposal
    result = (None, "none", audit)
    _PROPOSAL_CACHE[cache_key] = result
    return result


# Load .env at import time
load_dotenv()
