"""Ask Aegis over parties, approvals, renewals, notices and trademarks (36 tools became 46).

Failures this guards:
* a chat action skipping the page's own checks: adding a legal entity without admin rights, deciding a
  renewal with read-only access, acting on a notice the user cannot see, handing an approval to someone
  the page would refuse;
* a read action (view the chain, the renewal recommendation, a notice's dates) asking for a Confirm card;
* a write that answers without saying what changed or where to open it;
* create_intake_request adding a counterparty by a path that skips the register's own validation.

Runs against Postgres inside one rolled-back transaction; no AI or outside search is called.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.models  # noqa: F401  (registers every mapper)
from app.ai import tool_runtime as tr
from app.ai.tool_registry import tool_registry
from app.approvals.models import ApprovalRequest
from app.contracts.models import Contract
from app.core.audit import AuditLog
from app.notices import access as notice_access
from app.notices.models import Notice, NoticeCategory
from app.parties.models import Counterparty, LegalEntity
from app.renewals.models import RenewalEvent
from tests import test_ask_aegis_intake_tools as intake
from tests import test_ask_aegis_merged_tools as merged

db, me, _screen_ok, _staff = intake.db, intake.me, intake._screen_ok, intake._staff
_contract, NoDB = merged._contract, merged.NoDB

LEGAL = ("intake:create", "contract:read", "contract:renew", "approval:decide", "notice:assigned", "notice:read",
         "notice:create", "notice:update", "trademark:read", "trademark:create", "trademark:search")


def _run(db, user, tool, **args):
    spec = tool_registry.get(tool)
    return asyncio.run(tr.ToolRuntime()._execute_validated(
        db, tool_name=tool, payload=spec.input_model(**args), user=user, session_id="s-1"))


def _refused_before_card(monkeypatch, tool, perms, **args):
    """execute() with only ``perms``: the 403 comes before anything is recorded or a card is shown."""
    monkeypatch.setattr(tr, "is_tool_enabled", lambda db, **kw: True)
    user = SimpleNamespace(id="u-1", org_id="org-1", permission_values=set(perms))
    store = NoDB()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(tr.tool_runtime.execute(store, tool_name=tool, user=user, session_id="s-1", tool_input=args))
    assert exc.value.status_code == 403 and store.added == []
    return exc.value.detail


def _audited(db, resource_id, action):
    return db.query(AuditLog).filter_by(resource_id=resource_id, action=action).count()


# --- modes and permissions, before the card ---------------------------------------------------------

def test_read_actions_need_no_card_and_writes_do():
    modes = {(n, a): tool_registry.get(n).mode({"action": a}) for n, a in [
        ("get_approval_chain", "view"), ("get_approval_chain", "reassign"), ("decide_renewal", "recommend"),
        ("decide_renewal", "decide"), ("decide_renewal", "confirm_dates"),
        ("notice_deadlines_and_hearings", "list"), ("notice_deadlines_and_hearings", "add_deadline"),
        ("notice_action", "acknowledge"), ("draft_notice_response", "record_response"),
        ("find_trademarks", "search"), ("trademark_clearance", "similar")]}
    assert {k for k, v in modes.items() if v == "read"} == {
        ("get_approval_chain", "view"), ("decide_renewal", "recommend"), ("notice_deadlines_and_hearings", "list"),
        ("find_trademarks", "search"), ("trademark_clearance", "similar")}
    for name in ("save_party", "log_notice", "file_trademark_request"):
        assert tool_registry.get(name).mode({"action": "add", "direction": "outgoing"}) == "confirm"
    assert tool_registry.get("find_party").mode({}) == "read"


@pytest.mark.parametrize(("tool", "perms", "args", "needed"), [
    ("save_party", {"intake:create"}, {"action": "add", "kind": "legal_entity", "name": "Acme India"}, "admin_panel:access"),
    ("save_party", {"intake:create"}, {"action": "update", "party_id": "p", "jurisdiction": "UK"}, "admin_panel:access"),
    ("get_approval_chain", {"contract:read"}, {"contract_id": "c", "action": "reassign", "new_approver": "x"}, "approval:decide"),
    ("decide_renewal", {"contract:read"}, {"renewal_id": "r", "action": "decide", "decision": "renew"}, "contract:renew"),
    ("decide_renewal", {"contract:read"}, {"renewal_id": "r", "action": "confirm_dates"}, "contract:renew"),
    ("notice_action", {"notice:assigned"}, {"notice_id": "n", "action": "legal_hold", "on": True}, "admin_panel:access"),
    ("log_notice", {"notice:assigned"}, {"direction": "outgoing"}, "notice:create"),
    ("file_trademark_request", {"trademark:read"}, {"name": "AEGIS"}, "trademark:create"),
    ("trademark_clearance", {"trademark:read"}, {"action": "similar", "mark": "AEGIS"}, "trademark:search"),
    ("trademark_clearance", {"trademark:read"}, {"action": "classify_goods", "mark": "AEGIS"}, "trademark:create"),
])
def test_an_action_without_the_pages_permission_is_refused_before_the_card(monkeypatch, tool, perms, args, needed):
    assert needed in _refused_before_card(monkeypatch, tool, perms, **args)


def test_a_member_may_add_a_counterparty_but_not_without_its_details(db, me, monkeypatch):
    member = _staff(db, me, monkeypatch, "intake:create")
    out = _run(db, member, "save_party", action="add", name="Wipro Ltd", jurisdiction="India",
               contact_email="legal@wipro.example")
    assert out["saved"] and out["name"] == "Wipro Ltd" and out["changed"] == ["contact_email", "jurisdiction", "name"]
    assert _audited(db, out["party_id"], "counterparty.created") == 1
    assert _run(db, member, "find_party", q="wipro")["parties"][0]["party_id"] == out["party_id"]
    with pytest.raises(HTTPException) as exc:
        _run(db, member, "save_party", action="add", name="Infosys", jurisdiction="India")
    assert exc.value.status_code == 422 and "contact email" in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        _run(db, member, "save_party", action="add", name="wipro ltd", jurisdiction="India", contact_email="a@b.example")
    assert exc.value.status_code == 409


def test_an_admin_adds_a_legal_entity_and_updates_a_counterparty(db, me, monkeypatch):
    admin = _staff(db, me, monkeypatch, "intake:create", "admin_panel:access")
    ent = _run(db, admin, "save_party", action="add", kind="legal_entity", name="Aegis India Pvt Ltd",
               aliases=["Aegis India"])
    assert db.get(LegalEntity, ent["party_id"]).aliases == ["Aegis India"] and ent["link"] == "/admin"
    cp = Counterparty(org_id=me.org_id, name="Globex", jurisdiction="US", contact_email="x@globex.example")
    db.add(cp)
    db.flush()
    out = _run(db, admin, "save_party", action="update", party_id=cp.id, jurisdiction="UK")
    assert out["jurisdiction"] == "UK" and out["changed"] == ["jurisdiction"]
    with pytest.raises(HTTPException) as exc:
        _run(db, admin, "save_party", action="update", party_id=cp.id)
    assert exc.value.status_code == 422


def test_create_intake_request_adds_a_new_counterparty_through_the_register(db, me, monkeypatch):
    """The hidden counterparty creation runs save_party's path: same validation, same audit row."""
    seen = []
    real = tr.ops.save_party
    monkeypatch.setattr(tr.ops, "save_party", lambda db, **kw: seen.append(kw) or real(db, **kw))
    out = intake._file(db, me)
    assert seen and seen[0]["action"] == "add" and seen[0]["kind"] == "counterparty"
    cp = db.query(Counterparty).filter_by(org_id=me.org_id, name="Wipro").one()
    assert _audited(db, cp.id, "counterparty.created") == 1 and out["id"]


# --- approvals ----------------------------------------------------------------------------------------

def _chain(db, contract, approver, requester):
    req = ApprovalRequest(org_id=contract.org_id, contract_id=contract.id, requested_by_user_id=requester.id,
                          approver_user_id=approver.id, step_order=1, status="pending", metadata_json={})
    db.add(req)
    db.flush()
    return req


def test_the_chain_is_viewed_and_the_pending_step_reassigned(db, me, monkeypatch):
    from app.approvals import service as approvals_service

    approver = _staff(db, me, monkeypatch, *LEGAL)
    deputy = intake.User(org_id=me.org_id, email="deputy@example.com", full_name="Deputy", hashed_password="h",
                         status="active")
    db.add(deputy)
    db.flush()
    contract = _contract(db, approver, lifecycle_stage="approval")
    step = _chain(db, contract, approver, me)
    view = _run(db, approver, "get_approval_chain", contract_id=contract.id)
    assert [s["approval_request_id"] for s in view["steps"]] == [step.id] and view["link"] == f"/contracts/{contract.id}"

    monkeypatch.setattr(approvals_service.org_access, "effective_permission_values_for_users",
                        lambda db, org_id, user_ids: {u: {"approval:decide"} for u in user_ids})
    out = _run(db, approver, "get_approval_chain", contract_id=contract.id, action="reassign", new_approver="Deputy")
    assert out["reassigned"] and out["new_approver"] == "Deputy"
    assert db.get(ApprovalRequest, step.id).approver_user_id == deputy.id


def test_reassign_is_refused_when_nothing_is_pending_or_the_user_is_not_the_approver(db, me, monkeypatch):
    legal = _staff(db, me, monkeypatch, *LEGAL)
    contract = _contract(db, legal, lifecycle_stage="approval")
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "get_approval_chain", contract_id=contract.id, action="reassign", new_approver="me")
    assert exc.value.status_code == 409
    _chain(db, contract, me, me)  # someone else's step
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "get_approval_chain", contract_id=contract.id, action="reassign", new_approver="Requester")
    assert exc.value.status_code == 403


def test_the_chain_of_a_contract_the_user_cannot_open_is_refused(db, me, monkeypatch):
    outsider = _staff(db, me, monkeypatch, "contract:read")
    contract = _contract(db, me)
    with pytest.raises(HTTPException) as exc:
        _run(db, outsider, "get_approval_chain", contract_id=contract.id)
    assert exc.value.status_code in (403, 404)


# --- renewals -----------------------------------------------------------------------------------------

def test_a_renewal_is_recommended_decided_and_its_dates_confirmed(db, me, monkeypatch):
    from app.renewals import recommendation

    legal = _staff(db, me, monkeypatch, *LEGAL)
    contract = _contract(db, legal)
    row = RenewalEvent(org_id=me.org_id, contract_id=contract.id, expiration_date=date.today() + timedelta(days=60),
                       metadata_json={})
    db.add(row)
    db.flush()
    monkeypatch.setattr(recommendation, "recommend_renewal",
                        lambda db, **kw: {"recommendation": "renew", "rationale": "Fair terms."})
    rec = _run(db, legal, "decide_renewal", contract_id=contract.id, action="recommend")
    assert rec["recommendation"]["recommendation"] == "renew" and rec["decision"] == "undecided"
    out = _run(db, legal, "decide_renewal", renewal_id=row.id, action="decide", decision="renew", note="Keep it")
    assert out["decided"] and out["decision"] == "renew" and out["link"] == "/renewals"
    new_end = date.today() + timedelta(days=400)
    out = _run(db, legal, "decide_renewal", renewal_id=row.id, action="confirm_dates", expiration_date=new_end)
    assert out["dates_confirmed"] and out["expiration_date"] == new_end.isoformat()
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "decide_renewal", renewal_id=row.id, action="decide")
    assert exc.value.status_code == 422


def test_a_renewal_on_a_contract_the_user_cannot_open_is_refused(db, me, monkeypatch):
    outsider = _staff(db, me, monkeypatch, *LEGAL)
    contract = _contract(db, me)
    row = RenewalEvent(org_id=me.org_id, contract_id=contract.id, metadata_json={})
    db.add(row)
    db.flush()
    with pytest.raises(HTTPException) as exc:
        _run(db, outsider, "decide_renewal", renewal_id=row.id, action="decide", decision="terminate")
    assert exc.value.status_code in (403, 404)
    assert db.get(Contract, contract.id).lifecycle_stage != "closed"


# --- notices ------------------------------------------------------------------------------------------

@pytest.fixture
def legal(db, me, monkeypatch):
    monkeypatch.setattr(notice_access, "viewer_permissions", lambda db, user: user.permission_values)
    return _staff(db, me, monkeypatch, *LEGAL, "admin_panel:access")


def _notice(db, owner, **kw):
    n = Notice(**{"org_id": owner.org_id, "direction": "received", "source": "upload", "review_state": "passed",
                  "status": "open", "subject": "Demand for payment", "owner_user_id": owner.id, **kw})
    db.add(n)
    db.flush()
    return n


def test_an_outgoing_and_an_incoming_notice_are_logged(db, me, legal, monkeypatch, tmp_path):
    from app.integrations.storage import StorageService
    from app.notices import reading, registration

    db.add_all([LegalEntity(org_id=me.org_id, name="Aegis India"),
                NoticeCategory(org_id=me.org_id, key="payment", name="Payment demand")])
    db.flush()
    out = _run(db, legal, "log_notice", direction="outgoing", subject="Notice of breach", counterparty_name="Globex",
               legal_entity="aegis india", category="payment", reply_by=date.today() + timedelta(days=15))
    assert out["logged"] and out["direction"] == "sent" and out["link"] == f"/notices/{out['notice_id']}"
    assert out["next_deadline"] == (date.today() + timedelta(days=15)).isoformat()

    monkeypatch.setattr(registration, "storage_service", StorageService(root=tmp_path))
    monkeypatch.setattr(reading, "queue_reading", lambda *a, **k: None)
    got = _run(db, legal, "log_notice", direction="incoming", text="Pay INR 5,00,000 within 15 days.",
               received_via="email", received_on=date.today())
    assert got["logged"] and got["direction"] == "received" and db.get(Notice, got["notice_id"]).source == "upload"


@pytest.mark.parametrize(("args", "words"), [
    ({"direction": "incoming", "received_via": "email", "received_on": "2026-12-01"}, "text"),
    ({"direction": "outgoing", "subject": "x", "counterparty_name": "y", "category": "z"}, "legal_entity"),
    ({"direction": "outgoing", "subject": "x", "counterparty_name": "y", "legal_entity": "Nobody", "category": "z"}, "No single legal entity"),
])
def test_logging_a_notice_without_what_it_needs_is_refused_in_words(db, me, legal, args, words):
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "log_notice", **args)
    assert words in exc.value.detail


def test_notice_actions_run_the_pages_own_steps(db, me, legal):
    n = _notice(db, legal)
    assert _run(db, legal, "notice_action", notice_id=n.id, action="acknowledge")["status"] == "acknowledged"
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "notice_action", notice_id=n.id, action="escalate", reason="x")
    assert exc.value.status_code == 422
    out = _run(db, legal, "notice_action", notice_id=n.id, action="legal_hold", on=True)
    assert out["legal_hold"] is True and out["done"] == "legal_hold"
    out = _run(db, legal, "notice_action", notice_id=n.id, action="reassign", owner="Requester", reason="Theirs")
    assert out["owner"] == "Requester"
    out = _run(db, legal, "notice_action", notice_id=n.id, action="close", note="Settled")
    assert out["status"] == "closed" and out["link"] == f"/notices/{n.id}"


def test_a_notice_the_user_cannot_see_is_not_found(db, me, monkeypatch):
    monkeypatch.setattr(notice_access, "viewer_permissions", lambda db, user: user.permission_values)
    member = _staff(db, me, monkeypatch, "notice:assigned")
    n = _notice(db, me)
    for tool, args in (("notice_action", {"action": "acknowledge"}), ("notice_deadlines_and_hearings", {"action": "list"}),
                       ("draft_notice_response", {"action": "record_response", "summary": "x", "responded_on": "2026-12-01"})):
        with pytest.raises(HTTPException) as exc:
            _run(db, member, tool, notice_id=n.id, **args)
        assert exc.value.status_code == 404, tool


def test_a_notices_deadlines_and_hearings_are_listed_and_changed(db, me, legal):
    n = _notice(db, legal)
    due = date.today() + timedelta(days=20)
    out = _run(db, legal, "notice_deadlines_and_hearings", notice_id=n.id, action="add_deadline", due_date=due,
               title="Reply due")
    [d] = out["deadlines"]
    assert d["due_date"] == due.isoformat() and d["title"] == "Reply due"
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "notice_deadlines_and_hearings", notice_id=n.id, action="replace_deadline",
             deadline_id=d["deadline_id"], due_date=due + timedelta(days=5))
    assert exc.value.status_code == 422 and "note" in exc.value.detail
    out = _run(db, legal, "notice_deadlines_and_hearings", notice_id=n.id, action="cancel_deadline",
               deadline_id=d["deadline_id"], reason="Paid in full")
    assert out["deadlines"] == []
    hday = date.today() + timedelta(days=3)
    out = _run(db, legal, "notice_deadlines_and_hearings", notice_id=n.id, action="add_hearing", hearing_date=hday,
               purpose="First hearing")
    [h] = out["hearings"]
    assert h["hearing_date"] == hday.isoformat()
    listed = _run(db, legal, "notice_deadlines_and_hearings", notice_id=n.id, action="list")
    assert [x["hearing_id"] for x in listed["hearings"]] == [h["hearing_id"]]


def test_the_reply_actually_sent_is_recorded(db, me, legal):
    n = _notice(db, legal)
    out = _run(db, legal, "draft_notice_response", notice_id=n.id, action="record_response",
               summary="Denied liability", responded_on=date.today())
    assert out["response_recorded"] and out["responded_on"] == date.today().isoformat()
    assert db.get(Notice, n.id).response_summary == "Denied liability"
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "draft_notice_response", notice_id=n.id, action="record_response")
    assert exc.value.status_code == 422


# --- trademarks ---------------------------------------------------------------------------------------

def test_a_trademark_is_filed_found_and_read(db, me, monkeypatch):
    legal = _staff(db, me, monkeypatch, *LEGAL)
    out = _run(db, legal, "file_trademark_request", name="AEGISLEX", goods_services="Legal software",
               nice_class="9", business_unit="Legal")
    assert out["filed"] and out["link"] == f"/trademarks/{out['trademark_id']}"
    assert _run(db, legal, "find_trademarks", q="aegislex")["trademarks"][0]["trademark_id"] == out["trademark_id"]
    got = _run(db, legal, "find_trademarks", action="get", trademark_id=out["trademark_id"])
    assert got["name"] == "AEGISLEX" and got["nice_class"] == "9"
    assert _run(db, legal, "find_trademarks", action="stats")["total"] >= 1
    assert "trademarks" in _run(db, legal, "find_trademarks", action="at_risk")
    assert "renewals" in _run(db, legal, "find_trademarks", action="calendar")
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "find_trademarks", action="get")
    assert exc.value.status_code == 422


def test_a_trademark_in_another_org_is_not_found(db, me, monkeypatch):
    legal = _staff(db, me, monkeypatch, *LEGAL)
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "find_trademarks", action="get", trademark_id="no-such-mark")
    assert exc.value.status_code == 404


def test_clearance_says_which_searches_are_not_set_up_and_an_ai_failure_in_words(db, me, monkeypatch):
    from app.trademarks import service as tm_service
    from app.trademarks.schemas import SearchSimilarResponse, SearchSummary, SourceResult

    legal = _staff(db, me, monkeypatch, *LEGAL)
    fake = SearchSimilarResponse(query_id="srch_1", summary=SearchSummary(
        high_risk_count=0, medium_risk_count=0, low_risk_count=0, recommendation="Clear"), sources={
        "signa": SourceResult(status="not_configured"),
        "internal_portfolio": SourceResult(status="complete", results=[{"name": "AEGIS", "similarity_score": 0.9}])})
    monkeypatch.setattr(tm_service.TrademarksService, "search_similar", lambda self, **kw: fake)
    out = _run(db, legal, "trademark_clearance", action="similar", mark="AEGISLEX")
    assert out["sources"]["signa"]["status"] == "not set up"
    assert out["sources"]["internal_portfolio"]["count"] == 1

    async def broken(self, **kw):
        raise RuntimeError("provider down")

    monkeypatch.setattr(tm_service.TrademarksService, "suggest_nice_class", broken)
    out = _run(db, legal, "trademark_clearance", action="classify_goods", mark="AEGISLEX")
    assert out["status"] == "unavailable"
    with pytest.raises(HTTPException) as exc:
        _run(db, legal, "trademark_clearance", action="explain_conflict", mark="AEGISLEX")
    assert exc.value.status_code == 422 and "source" in exc.value.detail
