# -*- coding: utf-8 -*-
"""Pydantic schema for LLM fix proposals."""

from typing import Literal
from pydantic import BaseModel, Field


class FixProposal(BaseModel, extra="forbid"):
    """LLM fix proposal (matches policy.FixProposal)."""
    decision: Literal["apply", "abstain"] = Field(..., description="apply|abstain")
    fix_kind: Literal["replace_field_path", "map_enum_value", "replace_param", "update_pagination", "none"] = Field(..., description="Fix kind")
    new_value: str = Field(default="", max_length=200, description="New value")
    new_style: Literal["", "cursor", "scroll", "link", "none"] = Field(default="", description="For update_pagination")
    confidence: Literal["high", "medium", "low"] = Field(default="high", description="Confidence level")
    rationale: str = Field(default="", max_length=400, description="Explanation")


# Flat JSON schema (no $ref/$defs) for LLM requests
FIX_PROPOSAL_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {
            "type": "string",
            "enum": ["apply", "abstain"],
            "description": "apply|abstain"
        },
        "fix_kind": {
            "type": "string",
            "enum": ["replace_field_path", "map_enum_value", "replace_param", "update_pagination", "none"],
            "description": "Fix kind"
        },
        "new_value": {
            "type": "string",
            "maxLength": 200,
            "description": "New value"
        },
        "new_style": {
            "type": "string",
            "description": "For update_pagination"
        },
        "confidence": {
            "type": "string",
            "enum": ["high", "medium", "low"],
            "description": "Confidence level"
        },
        "rationale": {
            "type": "string",
            "maxLength": 400,
            "description": "Explanation"
        }
    },
    "required": ["decision", "fix_kind", "new_value", "new_style", "confidence", "rationale"],
    "additionalProperties": False
}
