# -*- coding: utf-8 -*-
import pytest

from api_watcher.candidates import candidates_for
from api_watcher.spec_loader import Parameter
from helpers import P, op, spec, viol


def run(old, new, v, old_params=None, new_params=None):
    return candidates_for(v, spec(op("GET /users", old, old_params)),
                          spec(op("GET /users", new, new_params)))


def test_descend_returns_only_children_of_declared_type():
    old = {"data[].avatar": P("string")}
    new = {"data[].avatar": P("object"), "data[].avatar.url": P("string"),
           "data[].avatar.thumb": P("string"), "data[].avatar.size": P("integer")}
    v = viol(kind="type_mismatch", element="avatar", path="data[].avatar",
             declared_type="string", spec_type="object")
    got = run(old, new, v)
    assert {c.value for c in got} == {"data[].avatar.url", "data[].avatar.thumb"}
    assert all(c.basis == "descend" and c.fix_kind == "replace_field_path" for c in got)


def test_descend_negative():
    old = {"data[].avatar": P("string")}
    new = {"data[].avatar": P("object"), "data[].avatar.size": P("integer")}
    v = viol(kind="type_mismatch", element="avatar", path="data[].avatar",
             declared_type="string", spec_type="object")
    assert run(old, new, v) == []


def test_move_same_last_segment():
    got = run({"data[].email": P("string")}, {"data[].contact.email": P("string")}, viol())
    assert [(c.value, c.basis) for c in got] == [("data[].contact.email", "move")]


def test_rename_same_parent_similar_name():
    got = run({"data[].email_addr": P("string")}, {"data[].email_address": P("string")},
              viol(element="email_addr", path="data[].email_addr"))
    assert [(c.value, c.basis) for c in got] == [("data[].email_address", "rename")]
    assert got[0].similarity >= 0.8


def test_rename_negative():
    assert run({"data[].email": P("string")}, {"data[].phone": P("string")}, viol()) == []


def test_enum_similarity():
    v = viol(kind="enum_stale", element_type="enum", element="data[].status",
             path="data[].status", stale_values=["cancelled"])
    got = run({"data[].status": P("string", enum=["active", "cancelled"])},
              {"data[].status": P("string", enum=["active", "canceled"])}, v)
    assert [(c.value, c.old_value, c.fix_kind, c.basis) for c in got] == \
        [("canceled", "cancelled", "map_enum_value", "enum_similarity")]


def test_enum_negative():
    v = viol(kind="enum_stale", element_type="enum", element="data[].status",
             path="data[].status", stale_values=["cancelled"])
    got = run({"data[].status": P("string", enum=["active", "cancelled"])},
              {"data[].status": P("string", enum=["active", "deleted"])}, v)
    assert got == []


def test_param_similarity():
    v = viol(kind="param_missing", element_type="param", element="starting_after", path="")
    got = run({}, {}, v,
              old_params=[Parameter(name="starting_after", location="query", required=False, type="string")],
              new_params=[Parameter(name="starting_after_id", location="query", required=False, type="string")])
    assert [(c.value, c.fix_kind, c.basis) for c in got] == \
        [("starting_after_id", "replace_param", "param_similarity")]


def test_pagination_parent_is_first_and_link_style():
    v = viol(kind="pagination_path_missing", element_type="pagination",
             element="pages.next.starting_after", path="pages.next.starting_after")
    got = run({"pages.next.starting_after": P("string")}, {"pages.next": P("string")}, v)
    assert got[0].basis == "pagination_parent"
    assert (got[0].fix_kind, got[0].value, got[0].style) == ("update_pagination", "pages.next", "link")


def test_pagination_alt():
    v = viol(kind="pagination_path_missing", element_type="pagination",
             element="next_page", path="next_page")
    got = run({"next_page": P("string")}, {"pages.next": P("string"), "cursor": P("string")}, v)
    assert {c.value for c in got if c.basis == "pagination_alt"} == {"pages.next", "cursor"}


def test_max_five_dedupe_sorted():
    new = {f"data[].email{i}": P("string") for i in range(1, 10)}
    got = run({"data[].email": P("string")}, new, viol())
    assert len(got) == 5
    assert len({(c.fix_kind, c.value) for c in got}) == 5
    assert [c.similarity for c in got] == sorted((c.similarity for c in got), reverse=True)


@pytest.mark.parametrize("kind", ["op_missing", "required_param_unsupplied",
                                  "auth_scheme_missing", "param_undeclared", "enum_unhandled"])
def test_no_candidates_for_these_kinds(kind):
    assert run({}, {}, viol(kind=kind)) == []
