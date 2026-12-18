"""Ask Aegis across modules: search_everything, get_related and legal_dashboard (46 tools became 49).

Failures this guards:
* a search or a link leaking a record the user cannot open: a contract behind an ethical wall or owned by
  someone else, a notice outside their visibility, a module they have no permission or screen for;
* a link shown without saying where it came from, or a relation the app never records read as "none";
* a manager's dashboard showing a section the user's own permissions do not cover.

Runs against Postgres inside one rolled-back transaction; no AI is called.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

import app.models  # noqa: F401  (registers every mapper)
from app.ai import related as related_mod
from app.ai import tool_runtime as tr
from app.ai.tool_registry import tool_registry
from app.approvals.models import ApprovalRequest
from app.contract_brain.models import KnowledgeEdge, KnowledgeNode
from app.core.database import utcnow
from app.intake.models import IntakeRequest
from app.notices import access as notice_access
from app.notices.models import Notice
from app.obligations.models import Obligation
from app.parties.models import Counterparty
from app.renewals.models import RenewalEvent
from app.trademarks.models import Trademark
from tests import test_ask_aegis_intake_tools as intake
from tests import test_ask_aegis_merged_tools as merged

db, me, _screen_ok, _staff = intake.db, intake.me, intake._screen_ok, intake._staff
NoDB = merged.NoDB

ALL = ("assistant:use", "intake:create", "intake:read", "contract:read", "notice:assigned", "notice:read",
       "trademark:read", "obligation:read")


@pytest.fixture(autouse=True)
def _views(monkeypatch):
    """Notice visibility and screen access as the user's own permissions (a bare test user has no menu rows)."""
    monkeypatch.setattr(notice_access, "viewer_permissions", lambda db, user: user.permission_values)
    monkeypatch.setattr(related_mod, "_screen_open", lambda db, user, screen: True)


def _run(db, user, tool, **args):
    spec = tool_registry.get(tool)
    return asyncio.run(tr.ToolRuntime()._execute_validated(
        db, tool_name=tool, payload=spec.input_model(**args), user=user, session_id="s-1"))


def _contract(db, owner, **kw):
    from app.contracts.models import Contract

    c = Contract(**{"org_id": owner.org_id, "title": "Wipro NDA", "owner_user_id": owner.id, "contract_type": "nda", **kw})
    db.add(c)
    db.flush()
    return c


def _request(db, requester, **kw):
    r = IntakeRequest(org_id=requester.org_id, ref=f"REQ-{uuid.uuid4().hex[:6]}", type_label="Contract Question",
                      requester_user_id=requester.id, submitted_at=utcnow(), description="About Wipro", **kw)
    db.add(r)
    db.flush()
    return r


def _notice(db, owner, **kw):
    n = Notice(**{"org_id": owner.org_id, "direction": "received", "source": "upload", "review_state": "passed",
                  "status": "open", "subject": "Wipro demand", "owner_user_id": owner.id, **kw})
    db.add(n)
    db.flush()
    return n


def _hub(db, contract):
    node = KnowledgeNode(org_id=contract.org_id, node_type="contract", label=contract.title, contract_id=contract.id,
                         properties={})
    db.add(node)
    db.flush()
    return node


# --- search_everything --------------------------------------------------------------------------------

def test_one_search_finds_the_name_in_every_module_the_user_can_open(db, me, monkeypatch):
    legal = _staff(db, me, monkeypatch, *ALL)
    mine = _contract(db, legal, counterparty_name="Wipro Ltd")
    hidden = _contract(db, me, title="Wipro secret MSA")  # someone else's contract
    req = _request(db, me, subject="Wipro NDA")
    n = _notice(db, legal)
    db.add_all([Trademark(org_id=me.org_id, name="WIPROLEX", jurisdiction="IN"),
                Counterparty(org_id=me.org_id, name="Wipro Ltd", jurisdiction="India", contact_email="l@w.example")])
    db.flush()
    out = _run(db, legal, "search_everything", q="wipro")
    ids = {h["id"] for hits in out["results"].values() for h in hits}
    assert {mine.id, req.id, n.id} <= ids and hidden.id not in ids
    assert out["results"]["trademarks"][0]["title"] == "WIPROLEX"
    assert out["results"]["parties"][0]["kind"] == "counterparty"
    assert out["results"]["contracts"][0]["link"] == f"/contracts/{mine.id}"
    only = _run(db, legal, "search_everything", q="wipro", kinds=["notices"], limit=1)
    assert list(only["results"]) == ["notices"]


def test_search_skips_and_names_the_modules_the_user_cannot_open(db, me, monkeypatch):
    member = _staff(db, me, monkeypatch, "assistant:use", "intake:create", "notice:assigned")
    n_other = _notice(db, me)  # not the member's notice
    req_other = _request(db, me, subject="Wipro NDA")  # not the member's request
    out = _run(db, member, "search_everything", q="wipro")
    found = {h["id"] for hits in out["results"].values() for h in hits}
    assert n_other.id not in found and req_other.id not in found
    assert set(out["not_searched"]) == {"contracts", "trademarks"}

    monkeypatch.setattr(related_mod, "_screen_open", lambda db, user, screen: False)
    assert "notices" in _run(db, member, "search_everything", q="wipro")["not_searched"]


def test_a_search_needs_at_least_two_characters():
    with pytest.raises(ValidationError):
        tool_registry.get("search_everything").input_model(q="w")


# --- get_related --------------------------------------------------------------------------------------

def test_a_contracts_links_say_where_they_came_from_and_a_hidden_one_is_only_counted(db, me, monkeypatch):
    legal = _staff(db, me, monkeypatch, *ALL)
    cp = Counterparty(org_id=me.org_id, name="Wipro Ltd", jurisdiction="India", contact_email="l@w.example")
    db.add(cp)
    db.flush()
    c = _contract(db, legal, counterparty_id=cp.id, counterparty_name="Wipro Ltd", title="Wipro SOW")
    msa = _contract(db, legal, title="Wipro MSA")
    secret = _contract(db, me, title="Wipro amendment")  # linked, but not the legal user's to open
    req = _request(db, legal, contract_id=c.id)
    db.add_all([Obligation(org_id=me.org_id, contract_id=c.id, description="Pay the fee"),
                RenewalEvent(org_id=me.org_id, contract_id=c.id, metadata_json={}),
                ApprovalRequest(org_id=me.org_id, contract_id=c.id, requested_by_user_id=legal.id, step_order=1,
                                status="pending", metadata_json={})])
    sow, parent, amend = _hub(db, c), _hub(db, msa), _hub(db, secret)
    db.add_all([KnowledgeEdge(org_id=me.org_id, edge_type="governed_by", from_node_id=sow.id, to_node_id=parent.id,
                              properties={"inferred": True}),
                KnowledgeEdge(org_id=me.org_id, edge_type="supersedes", from_node_id=amend.id, to_node_id=sow.id,
                              properties={})])
    db.flush()
    out = _run(db, legal, "get_related", kind="contract", id=c.id)
    rel = out["related"]
    assert [x["id"] for x in rel["contracts"]] == [msa.id]
    assert rel["contracts"][0]["via"] == "this contract is governed by it (inferred)"
    assert secret.id not in str(out) and "Wipro amendment" not in str(out)
    assert out["hidden"] == "1 linked contract(s) you can't open"
    assert rel["requests"][0]["id"] == req.id and rel["requests"][0]["via"] == "the request this contract was made for"
    assert rel["counterparties"][0]["id"] == cp.id
    assert {"obligations", "renewals", "approvals"} <= set(rel)
    assert out["link"] == f"/contracts/{c.id}" and out["not_tracked"]


def test_a_counterpartys_contracts_requests_and_notices_are_linked(db, me, monkeypatch):
    legal = _staff(db, me, monkeypatch, *ALL)
    cp = Counterparty(org_id=me.org_id, name="Globex", jurisdiction="US", contact_email="x@globex.example")
    db.add(cp)
    db.flush()
    by_id = _contract(db, legal, counterparty_id=cp.id)
    by_name = _contract(db, legal, counterparty_name="globex")
    hidden = _contract(db, me, counterparty_id=cp.id)
    req = _request(db, me, counterparty_id=cp.id)
    n = _notice(db, legal, counterparty_name="Globex")
    out = _run(db, legal, "get_related", kind="counterparty", id="Globex")
    rel = out["related"]
    vias = {x["id"]: x["via"] for x in rel["contracts"]}
    assert vias == {by_id.id: "counterparty on the contract", by_name.id: "counterparty name on the contract"}
    assert hidden.id not in str(out) and out["hidden"].startswith("1 ")
    assert rel["requests"][0]["id"] == req.id and rel["notices"][0]["id"] == n.id


def test_a_request_found_by_ref_links_its_notice_and_trademark(db, me, monkeypatch):
    legal = _staff(db, me, monkeypatch, *ALL)
    n = _notice(db, legal)
    req = _request(db, legal, notice_id=n.id)
    tm = Trademark(org_id=me.org_id, name="AEGISLEX", jurisdiction="IN", source_intake_request_id=req.id)
    db.add(tm)
    db.flush()
    rel = _run(db, legal, "get_related", kind="request", id=req.ref)["related"]
    assert rel["notices"][0]["via"] == "the notice this request was raised from"
    assert rel["trademarks"][0]["id"] == tm.id
    tm_out = _run(db, legal, "get_related", kind="trademark", id=tm.id)
    assert tm_out["related"]["requests"][0]["id"] == req.id and "oppositions" in tm_out["not_tracked"][0]


def test_related_is_refused_for_a_record_the_user_cannot_open(db, me, monkeypatch):
    member = _staff(db, me, monkeypatch, "assistant:use", "intake:create", "notice:assigned", "contract:read")
    for kind, rid in (("notice", _notice(db, me).id), ("request", _request(db, me).id),
                      ("contract", _contract(db, me).id)):
        with pytest.raises(HTTPException) as exc:
            _run(db, member, "get_related", kind=kind, id=rid)
        assert exc.value.status_code in (403, 404), kind
    with pytest.raises(HTTPException) as exc:
        _run(db, member, "get_related", kind="trademark", id="x")
    assert exc.value.status_code == 403


def test_only_depth_one_is_offered():
    with pytest.raises(ValidationError):
        tool_registry.get("get_related").input_model(kind="contract", id="c", depth=2)


# --- legal_dashboard ----------------------------------------------------------------------------------

def test_the_dashboard_combines_the_page_summaries(db, me, monkeypatch):
    legal = _staff(db, me, monkeypatch, *ALL)
    c = _contract(db, legal, lifecycle_stage="active")
    db.add(RenewalEvent(org_id=me.org_id, contract_id=c.id, expiration_date=date.today() + timedelta(days=20),
                        metadata_json={}))
    _request(db, me, assigned_to_user_id=legal.id)
    db.flush()
    out = _run(db, legal, "legal_dashboard", period_days=30)
    assert out["requests"]["open_total"] >= 1 and out["requests"]["filed_in_period_by_type"]["Contract Question"] >= 1
    assert out["contracts_by_stage"]["active"] == 1
    assert out["renewals_coming_up"]["count"] == 1 and out["renewals_coming_up"]["next"][0]["contract_id"] == c.id
    assert {"notices", "obligations", "trademarks"} <= set(out) and "omitted" not in out


def test_dashboard_sections_the_user_cannot_see_are_omitted_and_named(db, me, monkeypatch):
    ops = _staff(db, me, monkeypatch, "intake:read")
    out = _run(db, ops, "legal_dashboard")
    assert set(out["omitted"]) == {"notices", "obligations", "contracts", "renewals", "trademarks"}
    assert "contracts_by_stage" not in out and "notices" not in out
    with pytest.raises(HTTPException) as exc:
        _run(db, ops, "legal_dashboard", team_id="no-such-team")
    assert exc.value.status_code == 404


def test_the_dashboard_needs_the_legal_teams_permission(monkeypatch):
    monkeypatch.setattr(tr, "is_tool_enabled", lambda db, **kw: True)
    member = SimpleNamespace(id="u-1", org_id="org-1", permission_values={"assistant:use", "intake:create"})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(tr.tool_runtime.execute(NoDB(), tool_name="legal_dashboard", user=member, session_id="s-1",
                                            tool_input={}))
    assert exc.value.status_code == 403 and "intake:read" in exc.value.detail


def test_the_three_tools_are_reads_with_no_card():
    for name in ("search_everything", "get_related", "legal_dashboard"):
        assert tool_registry.get(name).mode({}) == "read"
