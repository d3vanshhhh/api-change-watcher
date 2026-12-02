# -*- coding: utf-8 -*-
from api_watcher.manifest import Column
from api_watcher.policy import FixProposal
from api_watcher.verifier import check_proposal, verify
from helpers import P, manifest, op, spec


def setup(response):
    m = manifest(columns=[Column(name="email", path="data[].email", type="string")])
    s = spec(op("GET /users", {"data[]": P("array"), **response}))
    vs = verify(m, s)
    base = {v.key for v in vs if v.severity == "blocking"}
    target = next(v for v in vs if v.kind == "path_missing" and v.element == "email")
    return m, s, base, target


def fix(value):
    return FixProposal(decision="apply", fix_kind="replace_field_path", new_value=value,
                       new_style="", confidence="high", rationale="t")


def test_valid_fix_passes():
    m, s, base, v = setup({"data[].contact.email": P("string")})
    c = check_proposal(m, v, fix("data[].contact.email"), s, base)
    assert c.resolved and c.passed and c.introduced == []


def test_hallucinated_path_is_not_resolved():
    m, s, base, v = setup({"data[].contact.email": P("string")})
    c = check_proposal(m, v, fix("data[].contact.mail"), s, base)
    assert c.resolved is False and c.passed is False


def test_fix_that_introduces_type_mismatch_fails():
    m, s, base, v = setup({"data[].count": P("integer")})
    c = check_proposal(m, v, fix("data[].count"), s, base)
    assert c.resolved is True and c.passed is False and len(c.introduced) == 1


def test_other_pre_existing_violations_do_not_block_a_good_fix():
    m = manifest(columns=[Column(name="email", path="data[].email", type="string"),
                          Column(name="phone", path="data[].phone", type="string")])
    s = spec(op("GET /users", {"data[]": P("array"), "data[].contact.email": P("string")}))
    vs = verify(m, s)
    base = {v.key for v in vs if v.severity == "blocking"}
    target = next(v for v in vs if v.element == "email")
    assert len(base) == 2
    c = check_proposal(m, target, fix("data[].contact.email"), s, base)
    assert c.passed
