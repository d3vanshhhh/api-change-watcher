# -*- coding: utf-8 -*-
"""Pydantic models for data connector manifests."""

import hashlib
import json
from typing import Optional, Literal
from pydantic import BaseModel, Field
import yaml

try:
    Loader = yaml.CSafeLoader
    Dumper = yaml.CSafeDumper
except AttributeError:
    Loader = yaml.SafeLoader
    Dumper = yaml.SafeDumper


class Auth(BaseModel, extra="forbid"):
    """Authentication configuration."""
    scheme: str = Field(..., description="Authentication scheme (e.g., 'bearer', 'oauth2')")


class PaginationConfig(BaseModel, extra="forbid"):
    """Pagination configuration for a stream."""
    style: Literal["cursor", "scroll", "link", "none"] = Field(..., description="Pagination style")
    request_param: Optional[str] = Field(None, description="Request parameter name for pagination")
    response_path: Optional[str] = Field(None, description="Response path to next page token/cursor")
    page_size_param: Optional[str] = Field(None, description="Query param for page size")


class Column(BaseModel, extra="forbid"):
    """Column definition in a stream."""
    name: str = Field(..., description="Column name")
    path: str = Field(..., description="Flattened response path (e.g., 'data[].email')")
    type: str = Field(..., description="Data type (string, integer, number, boolean, object, array)")


class EnumDeclaration(BaseModel, extra="forbid"):
    """Enum declaration with known values."""
    path: str = Field(..., description="Flattened response path")
    known_values: list[str] = Field(..., description="List of known enum values")


class Stream(BaseModel, extra="forbid"):
    """Data stream configuration."""
    name: str = Field(..., description="Stream name")
    op: str = Field(..., description="Normalized operation key (e.g., 'GET /contacts')")
    records_path: str = Field(..., description="Path to records array in response")
    params: list[str] = Field(default_factory=list, description="Query parameter names")
    undeclared_params: list[str] = Field(default_factory=list, description="Params the connector sends that the spec does not declare")
    pagination: PaginationConfig = Field(..., description="Pagination configuration")
    columns: list[Column] = Field(..., description="Column definitions")
    enums: list[EnumDeclaration] = Field(default_factory=list, description="Enum declarations")
    primary_key: str = Field(..., description="Primary key column name")


class Manifest(BaseModel, extra="forbid"):
    """Complete connector manifest."""
    connector: str = Field(..., description="Connector name")
    api_version: str = Field(..., description="API version")
    auth: Auth = Field(..., description="Authentication configuration")
    streams: list[Stream] = Field(..., description="Stream definitions")


def load_manifest(path: str) -> Manifest:
    """Load a manifest from a YAML file."""
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.load(f, Loader=Loader)
    return Manifest(**data)


def dump_manifest(manifest: Manifest) -> str:
    """Dump a manifest to YAML string."""
    return yaml.dump(manifest.model_dump(), Dumper=Dumper, sort_keys=False, allow_unicode=True)


def manifest_hash(manifest: Manifest) -> str:
    """Compute sha256 hash of canonical JSON representation."""
    canonical = json.dumps(manifest.model_dump(), sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()
