# -*- coding: utf-8 -*-
import pytest

from api_watcher.candidates import Candidate
from api_watcher.manifest import Column, EnumDeclaration, PaginationConfig
from api_watcher.policy import FixProposal, apply_fix, classify
from api_watcher.verifier import ProposalCheck
from helpers import manifest, viol

OK = ProposalCheck(passed=True, resolved=True, introduced=[], reason="ok")
BAD = ProposalCheck(passed=False, resolved=False, introduced=[], reason="nope")


def cand(value="data[].x", kind="replace_field_path", style=None):
    return Candidate(id="c1", fix_kind=kind, value=value, similarity=1.0, basis="move", style=style)


def prop(value="data[].x", kind="replace_field_path", decision="apply", conf="high", style=""):
    return FixProposal(decision=decision, fix_kind=kind, new_value=value, new_style=style,
                       confidence=conf, rationale="t")


@pytest.mark.parametrize("kind", ["op_missing", "required_param_unsupplied", "auth_scheme_missing"])
def test_cannot_fix_kinds(kind):
    assert classify(viol(kind=kind), None, [], None).status == "cannot_fix"


def test_nothing_to_go_on_is_cannot_fix():
    assert classify(viol(), None, [], None).status == "cannot_fix"


def test_candidates_but_no_proposal_needs_review():
    assert classify(viol(), None, [cand()], None).status == "needs_review"


def test_abstain_needs_review():
    p = prop(decision="abstain", kind="none", value="")
    assert classify(viol(), p, [cand()], None).status == "needs_review"


def test_pagination_always_needs_review():
    p = prop("pages.next", kind="update_pagination", style="link")
    c = [cand("pages.next", "update_pagination", "link")]
    assert classify(viol(kind="pagination_path_missing"), p, c, OK).status == "needs_review"


def test_approx_needs_review():
    assert classify(viol(approx=True), prop(), [cand()], OK).status == "needs_review"


def test_low_confidence_needs_review():
    assert classify(viol(), prop(conf="low"), [cand()], OK).status == "needs_review"


def test_ambiguous_needs_review():
    assert classify(viol(), prop(), [cand(), cand("data[].y")], OK).status == "needs_review"


def test_value_not_among_candidates_needs_review():
    assert classify(viol(), prop("data[].other"), [cand()], OK).status == "needs_review"


def test_failed_check_needs_review():
    assert classify(viol(), prop(), [cand()], BAD).status == "needs_review"


def test_happy_path_is_auto_verified():
    assert classify(viol(), prop(), [cand()], OK).status == "auto_verified"


def test_apply_fix_all_kinds_and_purity():
    m = manifest(columns=[Column(name="email", path="data[].email", type="string")],
                 enums=[EnumDeclaration(path="data[].status", known_values=["a", "cancelled"])],
                 params=["per_page"], undeclared=["per_page"],
                 pagination=PaginationConfig(style="cursor", request_param="per_page",
                                             response_path="pages.next.x", page_size_param="per_page"))
    before = m.model_dump()

    out = apply_fix(m, viol(), prop("data[].contact.email"))
    assert out.streams[0].columns[0].path == "data[].contact.email"

    ev = viol(kind="enum_stale", element_type="enum", element="data[].status",
              path="data[].status", stale_values=["cancelled"])
    out = apply_fix(m, ev, prop("canceled", kind="map_enum_value"))
    assert out.streams[0].enums[0].known_values == ["a", "canceled"]

    pv = viol(kind="param_missing", element_type="param", element="per_page", path="")
    s = apply_fix(m, pv, prop("page_size", kind="replace_param")).streams[0]
    assert s.params == ["page_size"] and s.undeclared_params == ["page_size"]
    assert s.pagination.request_param == "page_size" and s.pagination.page_size_param == "page_size"

    gv = viol(kind="pagination_path_missing", element_type="pagination",
              element="pages.next.x", path="pages.next.x")
    s = apply_fix(m, gv, prop("pages.next", kind="update_pagination", style="link")).streams[0]
    assert (s.pagination.style, s.pagination.response_path, s.pagination.request_param) == ("link", "pages.next", None)

    assert m.model_dump() == before
