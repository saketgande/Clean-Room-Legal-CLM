"""Ask Aegis with one tool per job: 51 tools became 36.

Failures this guards:
* a confirmation shown before the rename (or a stored chat) names an old tool and the confirm crashed with
  "Unknown assistant tool" instead of running the tool that took the job over;
* a merged tool's read action (list the suggestions) asking for a Confirm card, or its write action (accept
  one) running without one, or without the permission the page needs for it;
* the merged tools not reaching the handlers that always did the work.

Runs against Postgres inside one rolled-back transaction; no AI is called.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.models  # noqa: F401  (registers every mapper)
from app.ai import tool_runtime as tr
from app.ai.tool_registry import LEGACY_TOOLS, REMOVED_TOOLS, tool_registry
from app.ai.tool_runtime import ToolRuntime
from app.contracts.models import Contract
from app.core.enums import AssistantToolCallStatus
from app.intake.chat_filing import DRAFT_CHOICE_REFUSAL
from app.intake.models import IntakeRequest
from app.obligations.models import Obligation
from app.workflows.models import Workflow
from tests import test_ask_aegis_intake_tools as intake

# The same rolled-back transaction, user and screen check as the intake tools' tests.
db, me, _screen_ok, _file, _staff = intake.db, intake.me, intake._screen_ok, intake._file, intake._staff


def _run(db, user, tool, **args):
    spec = tool_registry.get(tool)
    return asyncio.run(ToolRuntime()._execute_validated(
        db, tool_name=tool, payload=spec.input_model(**args), user=user, session_id="s-1"))


def _contract(db, owner, **fields) -> Contract:
    c = Contract(org_id=owner.org_id, title="Wipro NDA", owner_user_id=owner.id, contract_type="nda", **fields)
    db.add(c)
    db.flush()
    return c


class NoDB:
    """execute() must refuse before it records or asks anything."""

    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    def scalar(self, _stmt):
        return None

    def flush(self):
        pass


# --- old names --------------------------------------------------------------------------------------

def test_every_old_name_maps_to_a_registered_tool_with_its_action():
    for old, (new, rewrite) in LEGACY_TOOLS.items():
        spec, args = tool_registry.resolve(old, {"request_id": "REQ-1"})
        assert spec.name == new and old not in {s.name for s in tool_registry.all()}
        spec.input_model.model_fields  # noqa: B018  (the new tool's input exists)
        assert args["request_id"] == "REQ-1", old
    assert tool_registry.resolve("complete_task", {"task_id": "t"})[1] == {"task_id": "t", "action": "complete"}
    assert tool_registry.resolve("find_in_contract", {"query": "cap"})[1] == {"search": "cap"}
    assert tool_registry.resolve("send_for_negotiation", {"party": "internal"})[1] == {"audience": "internal"}
    assert tool_registry.resolve("redline_against_playbook", {})[1] == {"redline": True}


def test_a_tool_taken_out_of_ask_aegis_is_refused_in_words():
    for name in REMOVED_TOOLS:
        with pytest.raises(HTTPException) as exc:
            tool_registry.resolve(name, {})
        assert exc.value.status_code == 410 and "no longer available" in exc.value.detail
    with pytest.raises(KeyError):
        tool_registry.resolve("made_up_tool", {})


def test_a_confirmation_minted_under_an_old_name_runs_the_tool_that_took_it_over(monkeypatch):
    monkeypatch.setattr(tr, "is_tool_enabled", lambda db, **kw: True)
    ran = {}

    async def fake_execute(db, *, tool_name, payload, user, session_id):
        ran.update(tool=tool_name, action=payload.action, task=payload.task_id)
        return {"completed": True}

    monkeypatch.setattr(tr.tool_runtime, "_execute_validated", fake_execute)
    call = SimpleNamespace(id="call-1", org_id="org-1", tool_name="complete_task", session_id="s-1",
                           status=AssistantToolCallStatus.CONFIRMED, started_at=None)

    class DB(NoDB):
        def scalar(self, _stmt):
            return call

    user = SimpleNamespace(id="u-1", org_id="org-1", permission_values={"*"})
    confirmation = SimpleNamespace(id="conf-1", tool_call_id="call-1", tool_input={"task_id": "t-1"})
    out = asyncio.run(tr.tool_runtime.execute_confirmed(DB(), confirmation=confirmation, user=user))
    assert out == {"completed": True} and ran == {"tool": "request_tasks", "action": "complete", "task": "t-1"}
    assert call.status == AssistantToolCallStatus.SUCCEEDED


def test_a_confirmation_for_a_removed_tool_fails_the_call_instead_of_leaving_it_open():
    call = SimpleNamespace(id="call-1", org_id="org-1", tool_name="archive_contract", session_id="s-1",
                           status=AssistantToolCallStatus.CONFIRMED)

    class DB(NoDB):
        def scalar(self, _stmt):
            return call

    user = SimpleNamespace(id="u-1", org_id="org-1", permission_values={"*"})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(tr.tool_runtime.execute_confirmed(
            DB(), confirmation=SimpleNamespace(id="c", tool_call_id="call-1", tool_input={}), user=user))
    assert exc.value.status_code == 410 and call.status == AssistantToolCallStatus.FAILED


# --- refused before the card ------------------------------------------------------------------------

def test_an_action_needing_more_than_the_tools_permission_is_refused_before_anything_is_recorded(monkeypatch):
    monkeypatch.setattr(tr, "is_tool_enabled", lambda db, **kw: True)
    reader = SimpleNamespace(id="u-1", org_id="org-1", permission_values={"contract:read"})
    db = NoDB()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(tr.tool_runtime.execute(db, tool_name="review_suggestions", user=reader, session_id="s-1",
                                            tool_input={"contract_id": "c-1", "action": "accept", "suggestion_id": "e"}))
    assert exc.value.status_code == 403 and "contract:redline" in exc.value.detail and db.added == []


@pytest.mark.parametrize(("args", "words"), [
    ({"mode": "free", "title": "Lease", "instructions": "A lease"}, DRAFT_CHOICE_REFUSAL),
    ({"mode": "free", "user_chose_free_drafting": True}, "title and instructions"),
    ({"mode": "template", "doc_type": "nda"}, "counterparty"),
])
def test_drafting_without_what_its_mode_needs_is_refused_before_the_card(monkeypatch, args, words):
    monkeypatch.setattr(tr, "is_tool_enabled", lambda db, **kw: True)
    user = SimpleNamespace(id="u-1", org_id="org-1", permission_values={"*"})
    db = NoDB()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(tr.tool_runtime.execute(db, tool_name="draft_contract", tool_input=args, user=user,
                                            session_id="s-1"))
    assert exc.value.status_code == 422 and words in exc.value.detail and db.added == []


# --- requests ---------------------------------------------------------------------------------------

def test_find_requests_shows_the_legal_team_the_pool_and_a_requester_only_their_own(db, me, monkeypatch):
    mine = _file(db, me)
    lawyer = _staff(db, me, monkeypatch, "intake:read", "intake:create")
    theirs = _file(db, lawyer, subject="DPA for Infosys", counterparty="Infosys")

    assert {r["ref"] for r in _run(db, me, "find_requests")["requests"]} == {mine["ref"]}
    pool = _run(db, lawyer, "find_requests")
    assert {mine["ref"], theirs["ref"]} <= {r["ref"] for r in pool["requests"]}
    assert [r["ref"] for r in _run(db, lawyer, "find_requests", q="Infosys")["requests"]] == [theirs["ref"]]
    assert [r["ref"] for r in _run(db, lawyer, "find_requests", mine=True)["requests"]] == [theirs["ref"]]
    assert pool["requests"][0]["link"].startswith("/intake?open=")


def test_assign_to_me_makes_the_caller_the_owner_and_find_by_me_shows_it(db, me, monkeypatch):
    req = _file(db, me)
    lawyer = _staff(db, me, monkeypatch, "intake:read", "intake:update", "intake:create")

    out = _run(db, lawyer, "assign_request", request_id=req["ref"], assignee="me")

    assert out["reassigned"] is True and db.get(IntakeRequest, req["id"]).assigned_to_user_id == lawyer.id
    assert [r["ref"] for r in _run(db, lawyer, "find_requests", assignee="me")["requests"]] == [req["ref"]]


def test_a_task_is_added_to_a_request_then_completed(db, me, monkeypatch):
    req = _file(db, me)
    lawyer = _staff(db, me, monkeypatch, "intake:read", "intake:update")

    added = _run(db, lawyer, "request_tasks", action="add", request_id=req["ref"], title="Check the term",
                 assignee="me")
    assert added["added"] is True and added["task"]["assignee_user_id"] == lawyer.id

    done = _run(db, lawyer, "request_tasks", action="complete", task_id=added["task"]["id"])
    assert done == {"completed": True, "task_id": added["task"]["id"]}
    with pytest.raises(HTTPException) as exc:
        _run(db, lawyer, "request_tasks", action="add", request_id=req["ref"])
    assert exc.value.status_code == 422


def test_request_workflow_lists_the_options_and_a_comment_needs_a_running_workflow(db, me):
    req = _file(db, me)  # this organisation has no workflow yet, so none started
    assert ToolRuntime()._latest_run(db, req["id"]) is None
    with pytest.raises(HTTPException) as exc:
        _run(db, me, "request_workflow", request_id=req["ref"], action="comment", note="Waiting on Wipro")
    assert exc.value.status_code == 404

    db.add(Workflow(org_id=me.org_id, name="NDA review", enabled=True, criteria={},
                    steps=[{"type": "human_task", "name": "Legal review"}]))
    db.add(Workflow(org_id=me.org_id, name="Switched off", enabled=False, criteria={}, steps=[]))
    db.flush()
    out = _run(db, me, "request_workflow", request_id=req["ref"], action="list_options")
    assert [w["name"] for w in out["workflows"]] == ["NDA review"]
    assert out["workflows"][0]["steps"] == ["Legal review"]


# --- contracts --------------------------------------------------------------------------------------

def test_contract_comments_are_listed_added_and_resolved(db, me):
    c = _contract(db, me)

    added = _run(db, me, "contract_comments", contract_id=c.id, action="add", body="Check clause 9")
    assert added["added"] is True
    [row] = _run(db, me, "contract_comments", contract_id=c.id)["comments"]
    assert row["body"] == "Check clause 9" and row["resolved"] is False and row["visibility"] == "internal"

    _run(db, me, "contract_comments", contract_id=c.id, action="resolve", comment_id=row["comment_id"])
    assert _run(db, me, "contract_comments", contract_id=c.id)["comments"] == []
    assert _run(db, me, "contract_comments", contract_id=c.id, include_resolved=True)["comments"][0]["resolved"]


def test_the_overview_adds_terms_parties_signers_and_history_to_the_status(db, me):
    c = _contract(db, me, value_amount=1000, currency="INR", jurisdiction="India")

    out = _run(db, me, "get_contract_overview", contract_id=c.id)

    assert out["lifecycle_stage"] == c.lifecycle_stage and out["link"] == f"/contracts/{c.id}"
    assert out["key_terms"]["governing_law"] == "India" and out["key_terms"]["currency"] == "INR"
    assert out["parties"] == [] and out["signature"] is None and out["stage_history"] == []
    assert "risk_band" in out and "risk_drivers" in out and "open_suggestions" in out


def test_signature_status_gives_the_status_and_the_link_to_sign(db, me):
    c = _contract(db, me)
    out = _run(db, me, "signature_status", contract_id=c.id)
    assert out["signature"] is None and out["sign_link"] == f"/contracts/{c.id}"


def test_read_contract_with_search_finds_text_instead_of_reading_it(db, me):
    c = _contract(db, me)
    out = _run(db, me, "read_contract", contract_id=c.id, search="liability")
    assert out == {"contract_id": c.id, "query": "liability", "matches": []}
    assert "text" in _run(db, me, "read_contract", contract_id=c.id)


def test_sharing_a_requests_contract_with_the_counterparty_gives_a_link(db, me):
    c = _contract(db, me)
    req = _file(db, me)
    db.get(IntakeRequest, req["id"]).contract_id = c.id
    db.flush()

    out = _run(db, me, "share_contract", request_id=req["ref"])

    assert out["status"] == "created" and out["contract_id"] == c.id and out["share_link"].startswith("/s/")


def test_an_obligations_date_is_set_and_confirmed(db, me):
    c = _contract(db, me)
    ob = Obligation(org_id=me.org_id, contract_id=c.id, description="Pay the fee")
    db.add(ob)
    db.flush()
    due = date.today() + timedelta(days=30)

    out = _run(db, me, "update_obligation", obligation_id=ob.id, action="set_date", due_date=due)

    assert out["updated"] is True and db.get(Obligation, ob.id).due_date == due
    with pytest.raises(HTTPException) as exc:
        _run(db, me, "update_obligation", obligation_id=ob.id, action="set_date")
    assert exc.value.status_code == 422


def test_my_work_returns_only_the_sections_asked_for(db, me):
    out = _run(db, me, "my_work", kinds=["tasks", "requests"])
    assert set(out) == {"window_days", "tasks", "assigned_requests"}
    everything = _run(db, me, "my_work")
    assert {"attention", "approvals", "renewals", "tasks", "assigned_requests"} <= set(everything)
