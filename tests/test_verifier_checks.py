# -*- coding: utf-8 -*-
"""Tests for individual verifier checks (V1-V6)."""

import pytest
from api_watcher.manifest import Manifest, Stream, Column, EnumDeclaration, Auth, PaginationConfig
from api_watcher.spec_loader import LoadedSpec, Operation, Parameter, PropertyInfo
from api_watcher.verifier import verify


def make_op(key, params=None, response_props=None):
    """Helper to create Operation with all required fields."""
    return Operation(
        normalized_key=key,
        original_path=key.split(" ", 1)[1] if " " in key else key,
        method=key.split(" ", 1)[0] if " " in key else "GET",
        parameters=params or [],
        request_props={},
        request_required=[],
        response_props=response_props or {},
        response_code="200",
        security=[]
    )


def test_v1_op_missing():
    """V1: Operation missing from spec."""
    spec = LoadedSpec(operations={}, security_schemes={}, stats={})
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="none"), columns=[], enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    op_missing = [v for v in violations if v.kind == "op_missing"]
    
    assert len(op_missing) == 1
    assert op_missing[0].element == "GET /users"
    assert op_missing[0].severity == "blocking"


def test_v2_param_missing():
    """V2: Declared param missing from spec."""
    spec = LoadedSpec(operations={"GET /users": make_op("GET /users")}, security_schemes={}, stats={})
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=["limit"], undeclared_params=[],
                       pagination=PaginationConfig(style="none"), columns=[], enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    param_missing = [v for v in violations if v.kind == "param_missing"]
    
    assert len(param_missing) == 1
    assert param_missing[0].element == "limit"
    assert param_missing[0].severity == "blocking"


def test_v2_param_undeclared():
    """V2 (AMEND-2): Param in undeclared_params but not in spec -> warn param_undeclared."""
    spec = LoadedSpec(operations={"GET /users": make_op("GET /users")}, security_schemes={}, stats={})
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=["limit"], undeclared_params=["limit"],
                       pagination=PaginationConfig(style="none"), columns=[], enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    param_undeclared = [v for v in violations if v.kind == "param_undeclared"]
    
    assert len(param_undeclared) == 1
    assert param_undeclared[0].element == "limit"
    assert param_undeclared[0].severity == "warn"


def test_v2_undeclared_param_now_declared():
    """AMEND-2: Param in undeclared_params but NOW declared in spec -> no violation."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", params=[Parameter(name="limit", location="query", required=False, type="integer", position=0)])
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=["limit"], undeclared_params=["limit"],
                       pagination=PaginationConfig(style="none"), columns=[], enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    param_violations = [v for v in violations if v.element == "limit"]
    
    assert len(param_violations) == 0


def test_v2_required_param_unsupplied():
    """V2: Required param not in stream params."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", params=[Parameter(name="api_key", location="query", required=True, type="string", position=0)])
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="none"), columns=[], enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    required_unsupplied = [v for v in violations if v.kind == "required_param_unsupplied"]
    
    assert len(required_unsupplied) == 1
    assert required_unsupplied[0].element == "api_key"
    assert required_unsupplied[0].severity == "blocking"


def test_v3_path_missing():
    """V3: Column path missing from response."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", response_props={
                "data[]": PropertyInfo(type="array", nullable=False, enum=None, approx=False),
                "data[].id": PropertyInfo(type="string", nullable=False, enum=None, approx=False)
            })
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="none"),
                       columns=[Column(name="id", path="data[].id", type="string"),
                               Column(name="email", path="data[].email", type="string")],
                       enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    path_missing = [v for v in violations if v.kind == "path_missing" and v.element == "email"]
    
    assert len(path_missing) == 1
    assert path_missing[0].severity == "blocking"


def test_v3_type_mismatch():
    """V3: Column type mismatch."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", response_props={
                "data[]": PropertyInfo(type="array", nullable=False, enum=None, approx=False),
                "data[].id": PropertyInfo(type="integer", nullable=False, enum=None, approx=False)
            })
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="none"),
                       columns=[Column(name="id", path="data[].id", type="string")],
                       enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    type_mismatch = [v for v in violations if v.kind == "type_mismatch"]
    
    assert len(type_mismatch) == 1
    assert type_mismatch[0].declared_type == "string"
    assert type_mismatch[0].spec_type == "integer"
    assert type_mismatch[0].severity == "blocking"


def test_v3_integer_accepted_for_number():
    """V3: integer accepted for number (no violation)."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", response_props={
                "data[]": PropertyInfo(type="array", nullable=False, enum=None, approx=False),
                "data[].count": PropertyInfo(type="number", nullable=False, enum=None, approx=False)
            })
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="none"),
                       columns=[Column(name="count", path="data[].count", type="integer")],
                       enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    type_mismatch = [v for v in violations if v.kind == "type_mismatch"]
    
    assert len(type_mismatch) == 0


def test_v4_enum_stale():
    """V4: Enum stale value (one per value)."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", response_props={
                "data[]": PropertyInfo(type="array", nullable=False, enum=None, approx=False),
                "data[].status": PropertyInfo(type="string", nullable=False, enum=["active", "deleted"], approx=False)
            })
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="none"), columns=[],
                       enums=[EnumDeclaration(path="data[].status", known_values=["active", "inactive", "suspended"])],
                       primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    enum_stale = [v for v in violations if v.kind == "enum_stale"]
    
    assert len(enum_stale) == 2
    stale_values = [v.stale_values[0] for v in enum_stale]
    assert "inactive" in stale_values
    assert "suspended" in stale_values


def test_v4_enum_unhandled():
    """V4: Enum unhandled (warn)."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", response_props={
                "data[]": PropertyInfo(type="array", nullable=False, enum=None, approx=False),
                "data[].status": PropertyInfo(type="string", nullable=False, enum=["active", "deleted", "pending"], approx=False)
            })
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="none"), columns=[],
                       enums=[EnumDeclaration(path="data[].status", known_values=["active", "deleted"])],
                       primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    enum_unhandled = [v for v in violations if v.kind == "enum_unhandled"]
    
    assert len(enum_unhandled) == 1
    assert enum_unhandled[0].severity == "warn"


def test_v5_pagination_param_missing():
    """V5: Pagination request_param missing."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", response_props={
                "data[]": PropertyInfo(type="array", nullable=False, enum=None, approx=False),
                "next_cursor": PropertyInfo(type="string", nullable=False, enum=None, approx=False)
            })
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="cursor", request_param="cursor", response_path="next_cursor"),
                       columns=[], enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    pag_param_missing = [v for v in violations if v.kind == "pagination_param_missing"]
    
    assert len(pag_param_missing) == 1
    assert pag_param_missing[0].element == "cursor"
    assert pag_param_missing[0].severity == "blocking"


def test_v5_pagination_path_missing():
    """V5: Pagination response_path missing."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", params=[Parameter(name="cursor", location="query", required=False, type="string", position=0)],
                                 response_props={"data[]": PropertyInfo(type="array", nullable=False, enum=None, approx=False)})
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=["cursor"], undeclared_params=[],
                       pagination=PaginationConfig(style="cursor", request_param="cursor", response_path="next_cursor"),
                       columns=[], enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    pag_path_missing = [v for v in violations if v.kind == "pagination_path_missing"]
    
    assert len(pag_path_missing) == 1
    assert pag_path_missing[0].element == "next_cursor"
    assert pag_path_missing[0].severity == "blocking"


def test_v5_link_requires_string():
    """V5: Pagination link response_path must be string."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", response_props={
                "data[]": PropertyInfo(type="array", nullable=False, enum=None, approx=False),
                "next": PropertyInfo(type="object", nullable=False, enum=None, approx=False)
            })
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="link", response_path="next"),
                       columns=[], enums=[], primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    pag_path_missing = [v for v in violations if v.kind == "pagination_path_missing"]
    
    assert len(pag_path_missing) == 1
    assert "must be string" in pag_path_missing[0].detail


def test_v6_auth_scheme_missing():
    """V6: Auth scheme missing from securitySchemes."""
    spec = LoadedSpec(operations={}, security_schemes={}, stats={})
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[]
    )
    
    violations = verify(manifest, spec)
    auth_missing = [v for v in violations if v.kind == "auth_scheme_missing"]
    
    assert len(auth_missing) == 1
    assert auth_missing[0].element == "bearer"
    assert auth_missing[0].severity == "blocking"


def test_approx_propagation():
    """Approx flag propagates from spec to violation."""
    spec = LoadedSpec(
        operations={
            "GET /users": make_op("GET /users", response_props={
                "data[]": PropertyInfo(type="array", nullable=False, enum=None, approx=False),
                "data[].status": PropertyInfo(type="string", nullable=False, enum=["active"], approx=True)
            })
        },
        security_schemes={}, stats={}
    )
    
    manifest = Manifest(
        connector="test", api_version="1.0", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op="GET /users", records_path="data[]", params=[], undeclared_params=[],
                       pagination=PaginationConfig(style="none"), columns=[],
                       enums=[EnumDeclaration(path="data[].status", known_values=["active", "inactive"])],
                       primary_key="id")]
    )
    
    violations = verify(manifest, spec)
    enum_stale = [v for v in violations if v.kind == "enum_stale"]
    
    assert len(enum_stale) == 1
    assert enum_stale[0].approx is True
