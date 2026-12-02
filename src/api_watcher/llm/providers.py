# -*- coding: utf-8 -*-
"""LLM provider implementations (httpx only, no vendor SDKs)."""

import json
import httpx
from typing import Optional, Any
from .schema import FIX_PROPOSAL_SCHEMA, FixProposal


class ProviderError(Exception):
    """LLM provider error."""
    pass


class GroqProvider:
    """Groq provider using httpx."""
    
    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        self.name = "groq"
    
    def generate(self, prompt: str, schema: dict, context: Optional[dict[str, Any]] = None) -> dict:
        """
        Generate structured output.
        
        Args:
            prompt: Prompt text
            schema: JSON schema
            context: Optional context (ignored by real providers)
        
        Returns:
            dict with parsed JSON response
        
        Raises:
            ProviderError on HTTP errors, timeout, bad JSON, etc.
        """
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": self.model,
                        "messages": [
                            {"role": "system", "content": "You are a helpful assistant that proposes fixes for API connector manifest violations."},
                            {"role": "user", "content": prompt}
                        ],
                        "temperature": 0,
                        "response_format": {
                            "type": "json_schema",
                            "json_schema": {
                                "name": "fix_proposal",
                                "strict": True,
                                "schema": schema
                            }
                        }
                    }
                )
                
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise ProviderError(f"HTTP {resp.status_code}")
                
                if resp.status_code != 200:
                    # Redact potential key leaks
                    error_text = resp.text.replace(self.api_key, "[REDACTED]")
                    raise ProviderError(f"HTTP {resp.status_code}: {error_text[:200]}")
                
                result = resp.json()
                content = result["choices"][0]["message"]["content"]
                return json.loads(content)
        
        except httpx.HTTPError as e:
            raise ProviderError(f"HTTP error: {type(e).__name__}")
        except json.JSONDecodeError as e:
            raise ProviderError(f"Bad JSON: {e}")
        except KeyError as e:
            raise ProviderError(f"Unexpected response structure: {e}")


class GeminiProvider:
    """Gemini provider using httpx."""
    
    def __init__(self, api_key: str, model: str):
        self.api_key = api_key
        self.model = model
        self.name = "gemini"
    
    def generate(self, prompt: str, schema: dict, context: Optional[dict[str, Any]] = None) -> dict:
        """
        Generate structured output.
        
        Args:
            prompt: Prompt text
            schema: JSON schema
            context: Optional context (ignored by real providers)
        
        Returns:
            dict with parsed JSON response
        
        Raises:
            ProviderError on HTTP errors, timeout, bad JSON, etc.
        """
        # Gemini doesn't support additionalProperties, remove it
        schema_copy = self._remove_additional_properties(schema)
        
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                    headers={
                        "x-goog-api-key": self.api_key,
                        "Content-Type": "application/json"
                    },
                    json={
                        "contents": [{
                            "parts": [{"text": prompt}]
                        }],
                        "generationConfig": {
                            "temperature": 0,
                            "responseMimeType": "application/json",
                            "responseSchema": schema_copy
                        }
                    }
                )
                
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise ProviderError(f"HTTP {resp.status_code}")
                
                if resp.status_code != 200:
                    # Redact potential key leaks
                    error_text = resp.text.replace(self.api_key, "[REDACTED]")
                    raise ProviderError(f"HTTP {resp.status_code}: {error_text[:200]}")
                
                result = resp.json()
                content = result["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(content)
        
        except httpx.HTTPError as e:
            raise ProviderError(f"HTTP error: {type(e).__name__}")
        except json.JSONDecodeError as e:
            raise ProviderError(f"Bad JSON: {e}")
        except KeyError as e:
            raise ProviderError(f"Unexpected response structure: {e}")
    
    def _remove_additional_properties(self, schema: dict) -> dict:
        """Recursively remove additionalProperties from schema."""
        if isinstance(schema, dict):
            result = {}
            for k, v in schema.items():
                if k != "additionalProperties":
                    result[k] = self._remove_additional_properties(v)
            return result
        elif isinstance(schema, list):
            return [self._remove_additional_properties(item) for item in schema]
        else:
            return schema


class MockBadProvider:
    """Mock provider that always proposes fabricated values (for adversarial testing)."""
    
    def __init__(self):
        self.name = "mock_bad"
        self.model = "mock_bad_model"
    
    def generate(self, prompt: str, schema: dict, context: Optional[dict[str, Any]] = None) -> dict:
        """
        Generate a plausible but FABRICATED fix proposal.
        
        Uses context to fabricate appropriate-looking values.
        Always returns decision=apply with a value that looks valid but doesn't exist in the spec.
        """
        # Use context to determine what kind of fabrication to make
        kind = context.get("kind", "unknown") if context else "unknown"
        fix_kind_hint = context.get("fix_kind_hint", "") if context else ""
        
        fix_kind = "replace_field_path"
        fabricated_value = ""
        
        if "path" in kind or "column" in kind or "path" in fix_kind_hint:
            fix_kind = "replace_field_path"
            # Find an existing parent in context and add fabricated child
            candidate_values = context.get("candidate_values", []) if context else []
            if candidate_values:
                base = candidate_values[0].split(".")[0] if "." in candidate_values[0] else "data"
                fabricated_value = f"{base}[].fabricated_url"
            else:
                fabricated_value = "data[].fabricated_url"
        elif "enum" in kind or "enum" in fix_kind_hint:
            fix_kind = "map_enum_value"
            # Take a stale value and append _x
            candidate_values = context.get("candidate_values", []) if context else []
            if candidate_values:
                fabricated_value = str(candidate_values[0]) + "_x"
            else:
                fabricated_value = "fabricated_enum_x"
        elif "param" in kind or "param" in fix_kind_hint:
            fix_kind = "replace_param"
            fabricated_value = "fabricated_param_x"
        elif "pagination" in kind or "pagination" in fix_kind_hint:
            fix_kind = "update_pagination"
            fabricated_value = "pages.fabricated"
        
        return {
            "decision": "apply",
            "fix_kind": fix_kind,
            "new_value": fabricated_value,
            "new_style": "link" if fix_kind == "update_pagination" else "",
            "confidence": "high",
            "rationale": "This is a fabricated proposal that will fail verification"
        }
