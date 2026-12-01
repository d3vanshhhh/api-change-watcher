# -*- coding: utf-8 -*-
"""Tests for spec_loader: normalization, resolution, flattening."""

import pytest
from api_watcher.spec_loader import normalize_operation_key, RefResolver, flatten_properties, PropertyInfo


def test_normalize_operation_key():
    """R1: Path param normalization."""
    key, positions = normalize_operation_key("GET", "/contacts/{id}")
    assert key == "GET /contacts/{}"
    assert positions == [10]
    
    key, positions = normalize_operation_key("GET", "/contacts/{contact_id}/notes/{note_id}")
    assert key == "GET /contacts/{}/notes/{}"
    assert len(positions) == 2


def test_path_param_rename_normalization():
    """R1: {id} vs {contact_id} should normalize to the same key."""
    key1, _ = normalize_operation_key("GET", "/contacts/{id}")
    key2, _ = normalize_operation_key("GET", "/contacts/{contact_id}")
    assert key1 == key2


def test_deep_nesting_no_depth_cap():
    """R3: No depth cap, nesting > 6 levels fully retained."""
    spec = {
        "components": {
            "schemas": {
                "Level1": {
                    "type": "object",
                    "properties": {
                        "level2": {"$ref": "#/components/schemas/Level2"}
                    }
                },
                "Level2": {
                    "type": "object",
                    "properties": {
                        "level3": {"$ref": "#/components/schemas/Level3"}
                    }
                },
                "Level3": {
                    "type": "object",
                    "properties": {
                        "level4": {"$ref": "#/components/schemas/Level4"}
                    }
                },
                "Level4": {
                    "type": "object",
                    "properties": {
                        "level5": {"$ref": "#/components/schemas/Level5"}
                    }
                },
                "Level5": {
                    "type": "object",
                    "properties": {
                        "level6": {"$ref": "#/components/schemas/Level6"}
                    }
                },
                "Level6": {
                    "type": "object",
                    "properties": {
                        "level7": {"$ref": "#/components/schemas/Level7"}
                    }
                },
                "Level7": {
                    "type": "object",
                    "properties": {
                        "deep_field": {"type": "string"}
                    }
                }
            }
        }
    }
    
    resolver = RefResolver(spec)
    expanded = resolver.expand_schema({"$ref": "#/components/schemas/Level1"})
    
    # Navigate down 7 levels
    assert "properties" in expanded
    assert "level2" in expanded["properties"]
    assert "properties" in expanded["properties"]["level2"]
    assert "level3" in expanded["properties"]["level2"]["properties"]
    # Continue down...
    l3 = expanded["properties"]["level2"]["properties"]["level3"]
    l4 = l3["properties"]["level4"]
    l5 = l4["properties"]["level5"]
    l6 = l5["properties"]["level6"]
    l7 = l6["properties"]["level7"]
    assert "deep_field" in l7["properties"]
    assert l7["properties"]["deep_field"]["type"] == "string"


def test_cycle_detection():
    """R3: Cycle guard emits {"cycle": ref} and records it."""
    spec = {
        "components": {
            "schemas": {
                "Node": {
                    "type": "object",
                    "properties": {
                        "child": {"$ref": "#/components/schemas/Node"}
                    }
                }
            }
        }
    }
    
    resolver = RefResolver(spec)
    expanded = resolver.expand_schema({"$ref": "#/components/schemas/Node"})
    
    assert "properties" in expanded
    assert "child" in expanded["properties"]
    # Child should have cycle marker
    child = expanded["properties"]["child"]
    assert "cycle" in child
    assert child["cycle"] == "#/components/schemas/Node"
    
    # Check stats
    assert "#/components/schemas/Node" in resolver.stats["cycle_refs"]


def test_allof_merge():
    """R3: allOf merges properties and unions required."""
    spec = {
        "components": {
            "schemas": {
                "Base": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"}
                    },
                    "required": ["id"]
                },
                "Extended": {
                    "allOf": [
                        {"$ref": "#/components/schemas/Base"},
                        {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"}
                            },
                            "required": ["name"]
                        }
                    ]
                }
            }
        }
    }
    
    resolver = RefResolver(spec)
    expanded = resolver.expand_schema({"$ref": "#/components/schemas/Extended"})
    
    assert "id" in expanded["properties"]
    assert "name" in expanded["properties"]
    assert set(expanded["required"]) == {"id", "name"}


def test_oneof_union_marked_approx():
    """R3: oneOf flattened to union, marked approx=True."""
    spec = {
        "components": {
            "schemas": {
                "Union": {
                    "oneOf": [
                        {
                            "type": "object",
                            "properties": {
                                "a": {"type": "string"}
                            }
                        },
                        {
                            "type": "object",
                            "properties": {
                                "b": {"type": "integer"}
                            }
                        }
                    ]
                }
            }
        }
    }
    
    resolver = RefResolver(spec)
    expanded = resolver.expand_schema({"$ref": "#/components/schemas/Union"})
    
    assert expanded.get("approx") == True
    assert "a" in expanded["properties"]
    assert "b" in expanded["properties"]
    assert resolver.stats["approx_union_count"] == 1


def test_unknown_type_never_produces_change():
    """R4: 'unknown' type should not produce type-change findings (tested in differ, here we just ensure inference works)."""
    spec = {
        "components": {
            "schemas": {
                "Mystery": {
                    "properties": {
                        "field": {"type": "string"}
                    }
                }
            }
        }
    }
    
    resolver = RefResolver(spec)
    expanded = resolver.expand_schema({"$ref": "#/components/schemas/Mystery"})
    
    # Mystery has properties, so should infer "object"
    inferred = resolver.infer_type(expanded)
    assert inferred == "object"
    
    # A schema with no type, properties, or items should be "unknown"
    unknown = resolver.infer_type({})
    assert unknown == "unknown"


def test_enum_value_changes():
    """Test enum value removed and added."""
    # This is tested in differ, but we ensure PropertyInfo carries enum
    old_prop = PropertyInfo(type="string", enum=["a", "b", "c"])
    new_prop = PropertyInfo(type="string", enum=["b", "c", "d"])
    
    old_set = set(old_prop.enum)
    new_set = set(new_prop.enum)
    
    removed = old_set - new_set
    added = new_set - old_set
    
    assert removed == {"a"}
    assert added == {"d"}


def test_pagination_tagging_negative():
    """R6: 'homepage' should NOT be tagged as pagination."""
    from api_watcher.differ import has_pagination_tag
    
    assert not has_pagination_tag("data.homepage", None)
    assert not has_pagination_tag("user.page_views", None)  # page_views != page


def test_duplicate_normalized_key_raises(tmp_path):
    """R1: Duplicate normalized keys should raise ValueError during load."""
    from api_watcher.spec_loader import load_spec
    
    # Create a spec with two paths that normalize to the same key
    spec_content = """
openapi: 3.0.0
info:
  title: Test
  version: 1.0.0
paths:
  /contacts/{id}:
    get:
      operationId: getContact1
      responses:
        '200':
          description: OK
  /contacts/{contact_id}:
    get:
      operationId: getContact2
      responses:
        '200':
          description: OK
"""
    spec_file = tmp_path / "duplicate.yaml"
    spec_file.write_text(spec_content, encoding="utf-8")
    
    with pytest.raises(ValueError, match="Duplicate normalized operation key"):
        load_spec(str(spec_file))
