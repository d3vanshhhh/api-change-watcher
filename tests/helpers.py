# -*- coding: utf-8 -*-
"""Tiny builders so tests stay short."""
from api_watcher.manifest import Auth, Manifest, PaginationConfig, Stream
from api_watcher.spec_loader import LoadedSpec, Operation, PropertyInfo
from api_watcher.verifier import Violation

BEARER = {"b": {"type": "http", "scheme": "bearer"}}


def P(t, enum=None, approx=False):
    return PropertyInfo(type=t, nullable=False, enum=enum, approx=approx)


def op(key, response=None, params=None):
    method, path = key.split(" ", 1)
    return Operation(normalized_key=key, original_path=path, method=method,
                     parameters=params or [], request_props={}, request_required=[],
                     response_props=response or {}, response_code="200", security=[])


def spec(*ops, schemes=None):
    return LoadedSpec(operations={o.normalized_key: o for o in ops},
                      security_schemes=BEARER if schemes is None else schemes)


def manifest(op_key="GET /users", columns=(), enums=(), params=(), undeclared=(),
             pagination=None, records="data[]"):
    return Manifest(
        connector="t", api_version="1", auth=Auth(scheme="bearer"),
        streams=[Stream(name="users", op=op_key, records_path=records,
                        params=list(params), undeclared_params=list(undeclared),
                        pagination=pagination or PaginationConfig(style="none"),
                        columns=list(columns), enums=list(enums), primary_key="id")])


def viol(**kw):
    base = dict(id="v-t", stream="users", element_type="column", element="email",
                kind="path_missing", severity="blocking", detail="d",
                op="GET /users", path="data[].email")
    base.update(kw)
    return Violation(**base)
