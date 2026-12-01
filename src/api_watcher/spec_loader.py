# -*- coding: utf-8 -*-
"""OpenAPI spec loader with $ref resolution and schema normalization."""

import re
import yaml
from typing import Any, Optional
from dataclasses import dataclass, field

try:
    Loader = yaml.CSafeLoader
except AttributeError:
    Loader = yaml.SafeLoader


@dataclass
class LoadedSpec:
    """Loaded and normalized spec with operation data."""
    operations: dict[str, "Operation"]
    security_schemes: dict[str, Any]
    stats: dict[str, Any] = field(default_factory=lambda: {
        "approx_union_count": 0,
        "cycle_refs": [],
        "missing_refs": []
    })


@dataclass
class Operation:
    """Single API operation."""
    normalized_key: str  # "METHOD /path/{}"
    original_path: str   # "/contacts/{contact_id}"
    method: str
    parameters: list["Parameter"]
    request_props: dict[str, "PropertyInfo"]
    request_required: list[str]
    response_props: dict[str, "PropertyInfo"]
    response_code: Optional[str]
    security: list[dict[str, Any]]


@dataclass
class Parameter:
    """API parameter."""
    name: str
    location: str  # "in" value: query, header, path, cookie
    required: bool
    type: str
    enum: Optional[list] = None
    position: Optional[int] = None  # For path params


@dataclass
class PropertyInfo:
    """Flattened property information."""
    type: str
    nullable: bool = False
    enum: Optional[list] = None
    required: bool = False
    approx: bool = False


class RefResolver:
    """Resolves $ref with memoization, cycle detection, and schema expansion."""
    
    def __init__(self, spec: dict[str, Any]):
        self.spec = spec
        self.memo: dict[str, Any] = {}
        self.resolve_stack: list[str] = []
        self.stats = {
            "approx_union_count": 0,
            "cycle_refs": [],
            "missing_refs": []
        }
    
    def resolve_ref(self, ref: str) -> dict[str, Any]:
        """Resolve a $ref. Raises on external refs, records cycles."""
        if not ref.startswith("#/"):
            raise ValueError(f"External $ref not supported: {ref}")
        
        if ref in self.memo:
            return self.memo[ref]
        
        if ref in self.resolve_stack:
            # Cycle detected
            if ref not in self.stats["cycle_refs"]:
                self.stats["cycle_refs"].append(ref)
            return {"cycle": ref}
        
        # Navigate to the ref
        parts = ref.split("/")[1:]  # skip leading '#'
        node = self.spec
        for p in parts:
            if isinstance(node, dict):
                node = node.get(p)
            else:
                # Cannot navigate through non-dict
                if ref not in self.stats["missing_refs"]:
                    self.stats["missing_refs"].append(ref)
                return {"missing_ref": ref}
            if node is None:
                # $ref not found
                if ref not in self.stats["missing_refs"]:
                    self.stats["missing_refs"].append(ref)
                return {"missing_ref": ref}
        
        self.resolve_stack.append(ref)
        resolved = self.expand_schema(node)
        self.resolve_stack.pop()
        self.memo[ref] = resolved
        return resolved
    
    def expand_schema(self, schema: Any, parent_approx: bool = False) -> dict[str, Any]:
        """Recursively expand $ref, allOf, oneOf, anyOf."""
        if not isinstance(schema, dict):
            return {}
        
        # Handle $ref
        if "$ref" in schema:
            return self.expand_schema(self.resolve_ref(schema["$ref"]), parent_approx)
        
        result = dict(schema)
        approx = parent_approx
        
        # Handle allOf: merge properties and union required
        if "allOf" in schema:
            merged_props = {}
            merged_req = set()
            merged_other = {}
            
            for sub in schema["allOf"]:
                expanded = self.expand_schema(sub, parent_approx)
                if "properties" in expanded:
                    merged_props.update(expanded["properties"])  # later wins
                if "required" in expanded:
                    merged_req.update(expanded["required"])
                for k, v in expanded.items():
                    if k not in ("properties", "required", "allOf"):
                        merged_other[k] = v  # later wins
            
            result = merged_other
            if merged_props:
                result["properties"] = merged_props
            if merged_req:
                result["required"] = sorted(merged_req)
            # Remove allOf from result
            result.pop("allOf", None)
        
        # Handle oneOf/anyOf: union of properties, mark approx
        elif "oneOf" in schema or "anyOf" in schema:
            self.stats["approx_union_count"] += 1
            approx = True
            choice_key = "oneOf" if "oneOf" in schema else "anyOf"
            
            combined_props = {}
            combined_req = set()
            
            for sub in schema[choice_key]:
                expanded = self.expand_schema(sub, approx)
                if "properties" in expanded:
                    combined_props.update(expanded["properties"])
                if "required" in expanded:
                    combined_req.update(expanded["required"])
            
            result = {k: v for k, v in schema.items() if k not in (choice_key,)}
            result["approx"] = True
            if combined_props:
                result["properties"] = combined_props
            if combined_req:
                result["required"] = sorted(combined_req)
        
        # Recurse into properties
        if "properties" in result:
            new_props = {}
            for pname, pschema in result["properties"].items():
                new_props[pname] = self.expand_schema(pschema, approx)
            result["properties"] = new_props
        
        # Recurse into items (array)
        if "items" in result and isinstance(result["items"], dict):
            result["items"] = self.expand_schema(result["items"], approx)
        
        # Recurse into additionalProperties
        if "additionalProperties" in result and isinstance(result["additionalProperties"], dict):
            result["additionalProperties"] = self.expand_schema(result["additionalProperties"], approx)
        
        # Propagate approx flag
        if approx and "approx" not in result:
            result["approx"] = True
        
        return result
    
    def infer_type(self, schema: dict[str, Any]) -> str:
        """Infer type from schema (R4)."""
        if "type" in schema:
            t = schema["type"]
            if isinstance(t, list):
                # Remove 'null' and set nullable
                types = [x for x in t if x != "null"]
                return "|".join(types) if types else "unknown"
            return t
        
        if "properties" in schema:
            return "object"
        if "items" in schema:
            return "array"
        return "unknown"


def normalize_operation_key(method: str, path: str) -> tuple[str, list[int]]:
    """
    Normalize operation key: replace {param} with {}, return (key, positions).
    Example: ("GET", "/contacts/{contact_id}/notes/{id}") -> ("GET /contacts/{}/notes/{}", [10, 21])
    """
    # Find all {param} positions
    positions = []
    for match in re.finditer(r'\{[^}]+\}', path):
        positions.append(match.start())
    
    # Replace all {param} with {}
    normalized_path = re.sub(r'\{[^}]+\}', '{}', path)
    key = f"{method.upper()} {normalized_path}"
    return key, positions


def flatten_properties(schema: dict[str, Any], prefix: str = "") -> dict[str, PropertyInfo]:
    """
    Flatten schema to dotted paths with PropertyInfo (R5).
    Arrays: append []. Approx flag is propagated.
    """
    result = {}
    props = schema.get("properties", {})
    required_set = set(schema.get("required", []))
    parent_approx = schema.get("approx", False)
    
    for pname, pschema in props.items():
        full_path = f"{prefix}.{pname}" if prefix else pname
        
        # Infer type (use the full logic from resolver)
        ptype = "unknown"
        if "type" in pschema:
            t = pschema["type"]
            if isinstance(t, list):
                types = [x for x in t if x != "null"]
                ptype = "|".join(types) if types else "unknown"
            else:
                ptype = t
        elif "properties" in pschema:
            ptype = "object"
        elif "items" in pschema:
            ptype = "array"
        
        nullable = False
        if "type" in pschema and isinstance(pschema["type"], list):
            nullable = "null" in pschema["type"]
        if "nullable" in pschema:
            nullable = pschema.get("nullable", False)
        
        enum_vals = pschema.get("enum")
        is_required = pname in required_set
        is_approx = parent_approx or pschema.get("approx", False)
        
        result[full_path] = PropertyInfo(
            type=ptype,
            nullable=nullable,
            enum=enum_vals,
            required=is_required,
            approx=is_approx
        )
        
        # Recurse for objects
        if ptype == "object" and "properties" in pschema:
            nested = flatten_properties(pschema, full_path)
            result.update(nested)
        
        # Handle arrays
        if ptype == "array" and "items" in pschema:
            items_schema = pschema["items"]
            array_path = f"{full_path}[]"
            
            item_type = "unknown"
            if "type" in items_schema:
                t = items_schema["type"]
                if isinstance(t, list):
                    types = [x for x in t if x != "null"]
                    item_type = "|".join(types) if types else "unknown"
                else:
                    item_type = t
            elif "properties" in items_schema:
                item_type = "object"
            elif "items" in items_schema:
                item_type = "array"
            
            item_nullable = False
            if "type" in items_schema and isinstance(items_schema["type"], list):
                item_nullable = "null" in items_schema["type"]
            if "nullable" in items_schema:
                item_nullable = items_schema.get("nullable", False)
            
            item_approx = is_approx or items_schema.get("approx", False)
            
            result[array_path] = PropertyInfo(
                type=item_type,
                nullable=item_nullable,
                enum=items_schema.get("enum"),
                required=False,
                approx=item_approx
            )
            
            if item_type == "object" and "properties" in items_schema:
                nested = flatten_properties(items_schema, array_path)
                result.update(nested)
    
    return result


def load_spec(spec_path: str) -> LoadedSpec:
    """Load an OpenAPI spec and extract normalized operations (R1-R5)."""
    with open(spec_path, "r", encoding="utf-8") as f:
        spec = yaml.load(f, Loader=Loader)
    
    resolver = RefResolver(spec)
    operations = {}
    
    paths = spec.get("paths", {})
    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        
        for method in ["get", "post", "put", "patch", "delete", "head", "options"]:
            if method not in path_item:
                continue
            op_obj = path_item[method]
            if not isinstance(op_obj, dict):
                continue
            
            # R1: Normalize operation key
            norm_key, path_param_positions = normalize_operation_key(method, path)
            
            if norm_key in operations:
                raise ValueError(f"Duplicate normalized operation key: {norm_key} (path: {path})")
            
            # Extract parameters
            params = []
            path_param_idx = 0
            for p in op_obj.get("parameters", []):
                p_expanded = resolver.expand_schema(p)
                pname = p_expanded.get("name", "")
                pin = p_expanded.get("in", "")
                
                # R2: Ignore Intercom-Version header
                if pname == "Intercom-Version" and pin == "header":
                    continue
                
                preq = p_expanded.get("required", False)
                pschema = p_expanded.get("schema", {})
                ptype = resolver.infer_type(pschema)
                penum = pschema.get("enum")
                
                position = None
                if pin == "path":
                    position = path_param_positions[path_param_idx] if path_param_idx < len(path_param_positions) else None
                    path_param_idx += 1
                
                params.append(Parameter(
                    name=pname,
                    location=pin,
                    required=preq,
                    type=ptype,
                    enum=penum,
                    position=position
                ))
            
            # R5: Request body (application/json only)
            req_props = {}
            req_required = []
            req_body = op_obj.get("requestBody", {})
            if req_body:
                content = req_body.get("content", {})
                json_content = content.get("application/json", {})
                if json_content:
                    schema = json_content.get("schema", {})
                    expanded_schema = resolver.expand_schema(schema)
                    req_props = flatten_properties(expanded_schema)
                    req_required = expanded_schema.get("required", [])
            
            # R5: Response (lowest 2xx with application/json)
            resp_props = {}
            responses = op_obj.get("responses", {})
            status_code = None
            for code in sorted(responses.keys()):
                if code.startswith("2"):
                    resp_obj = responses[code]
                    if not isinstance(resp_obj, dict):
                        continue
                    content = resp_obj.get("content", {})
                    json_content = content.get("application/json", {})
                    if json_content:
                        schema = json_content.get("schema", {})
                        expanded_schema = resolver.expand_schema(schema)
                        resp_props = flatten_properties(expanded_schema)
                        status_code = code
                        break
            
            # Security
            security = op_obj.get("security", [])
            
            operations[norm_key] = Operation(
                normalized_key=norm_key,
                original_path=path,
                method=method.upper(),
                parameters=params,
                request_props=req_props,
                request_required=req_required,
                response_props=resp_props,
                response_code=status_code,
                security=security
            )
    
    security_schemes = spec.get("components", {}).get("securitySchemes", {})
    
    return LoadedSpec(
        operations=operations,
        security_schemes=security_schemes,
        stats=resolver.stats
    )
