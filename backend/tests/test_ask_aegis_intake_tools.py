"""Ask Aegis filing and follow-up on a request, as one conversation and not four.

Failures this guards (seen filing an NDA for Wipro on 2026-12-08):
* the user asked in rounds: department, then purpose and value, then the new party's details;
* an NDA asked for an estimated value, which the NDA form never asks;
* "needed by next Friday" stored only as words, so the page showed the 24-hour SLA as the due date;
* answers given after filing went nowhere: no tool to save them, the "Needs info" warning stayed and the
  workflow never started, and the chat said they were "added as a comment" when no comment could exist;
* a chat NDA matched no "Used for" workflow because it has no request_form.

Runs against Postgres inside one rolled-back transaction.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (registers every mapper)
from app.ai.tool_registry import (
    AddRequestCommentInput,
    CreateIntakeRequestInput,
    IntakeRequestRef,
    UpdateIntakeRequestInput,
    tool_registry,
)
from app.ai.tool_runtime import ToolRuntime
from app.auth.models import User
from app.core.database import engine, new_uuid
from app.intake import chat_filing
from app.intake.models import IntakeComment, IntakeRequest
from app.intake.service import IntakeService
from app.organizations.models import Organization
from app.workflows import service as wf

NDA = "New agreement · NDA"
SOON = (date.today() + timedelta(days=10)).isoformat()
NDA_ANSWERS = {"paper": "our template", "nda_kind": "Mutual", "nda_term": "3 years", "governing_law": "India"}


@pytest.fixture
def db():
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def me(db):
    org = Organization(id=new_uuid(), name="ask aegis", slug=f"ask-aegis-{uuid.uuid4().hex[:8]}")
    db.add(org)
    db.flush()
    user = User(org_id=org.id, email=f"u-{uuid.uuid4().hex[:8]}@example.com", full_name="Requester",
                hashed_password="hash", status="active")
    db.add(user)
    db.flush()
    return user


@pytest.fixture(autouse=True)
def _screen_ok(monkeypatch):
    """The screen-level check is the route's own (tested elsewhere); a bare test user has no menu rows."""
    from app.core import screen_access

    monkeypatch.setattr(screen_access, "assert_screen_level", lambda *a, **k: None)


def _args(**over):
    base = {"type_label": NDA, "subject": "NDA with Wipro", "department": "Enterprise Systems",
            "description": "A mutual NDA with Wipro to discuss a test integration project.",
            "counterparty": "Wipro", "needed_by": SOON, "estimated_value": None,
            "counterparty_jurisdiction": "India", "counterparty_email": "legal@wipro.example",
            "answers": NDA_ANSWERS, "answers_confirmed": True}
    return {**base, **over}


def _file(db, me, **over) -> dict:
    return ToolRuntime()._create_intake_request(db, payload=CreateIntakeRequestInput(**_args(**over)), user=me)


# --- one checklist -------------------------------------------------------------------------------

def test_an_nda_asks_its_form_questions_and_never_a_value():
    keys = [q["key"] for q in chat_filing.checklist(NDA)]
    assert {"paper", "nda_kind", "nda_term", "governing_law", "needed_by", "department"} <= set(keys)
    assert "estimated_value" not in keys and "value" not in keys and "currency" not in keys
    direction = next(q for q in chat_filing.checklist(NDA) if q["key"] == "nda_direction")
    assert "One-way" in direction["only_if"]  # asked in the same message, not a second round
    assert "nda_direction" not in [q["key"] for q in chat_filing.checklist(NDA, {"nda_kind": "Mutual"})]


def test_a_services_agreement_asks_value_and_currency_from_its_form():
    keys = [q["key"] for q in chat_filing.checklist("New agreement · Services (MSA)")]
    assert "value" in keys and "currency" in keys and "nda_kind" not in keys


def test_everything_missing_comes_back_in_one_message_new_party_included(db, me):
    """Wipro is not in this organisation's register: its details are asked with everything else."""
    msg = chat_filing.filing_problem(db, me, _args(
        department=None, description="nda", answers=None,
        counterparty_jurisdiction=None, counterparty_email=None))
    assert msg.count("Ask the user") == 1 and "ONE message" in msg
    for words in ("department", "purpose", "Whose paper?", "jurisdiction", "contact email"):
        assert words in msg
    assert "estimated value" not in msg.lower()
    assert chat_filing.filing_problem(db, me, _args()) is None


def test_needed_by_in_words_is_sent_back_to_be_converted():
    msg = chat_filing.refusal(**{k: v for k, v in _args(needed_by="next Friday").items()
                                 if k not in ("counterparty_jurisdiction", "counterparty_email")})
    assert "YYYY-MM-DD" in msg and date.today().isoformat() in msg


def test_a_choice_that_is_not_an_option_is_refused_with_the_options():
    msg = chat_filing.refusal(**{k: v for k, v in _args(answers={**NDA_ANSWERS, "nda_kind": "both"}).items()
                                 if k not in ("counterparty_jurisdiction", "counterparty_email")})
    assert "nda_kind must be one of: Mutual, One-way" in msg


def test_get_request_form_lists_the_questions_and_today(db, me):
    out = chat_filing.request_form(db, me, type_label="new agreement · nda", counterparty="Wipro")
    assert out["type_label"] == NDA and out["agreement_type"] == "NDA" and out["today"]
    keys = [q["key"] for q in out["questions"]]
    assert "paper" in keys and "counterparty_email" in keys
    assert next(q for q in out["questions"] if q["key"] == "paper")["options"] == ["Our template", "Their paper"]
    assert "error" in chat_filing.request_form(db, me, type_label="Contract Review")


def test_the_new_tools_are_registered_with_the_right_gates():
    assert not tool_registry.get("get_request_form").requires_confirmation
    for name in ("update_intake_request", "add_request_comment", "draft_contract_from_request"):
        assert tool_registry.get(name).requires_confirmation, name
    assert "get_request_form" in tool_registry.get("create_intake_request").description


# --- filing ----------------------------------------------------------------------------------------

def test_a_chat_nda_stores_its_answers_date_and_type_and_returns_link_and_owner(db, me):
    out = _file(db, me)
    req = db.get(IntakeRequest, out["id"])
    fv = req.field_values
    assert fv["paper"] == "Our template"  # spelled as the form spells it
    assert fv["nda_kind"] == "Mutual" and fv["agreement_type"] == "NDA" and fv["needed_by"] == SOON
    assert "request_form" not in fv  # would demand every wizard field
    assert out["link"] == f"/intake?open={req.id}" and "owner" in out and "missing_info" in out


def test_a_chat_nda_rides_the_admins_nda_workflow():
    nda_flow = {"used_for": [{"form": "new_agreement", "agreement_type": "NDA"}]}
    msa_flow = {"used_for": [{"form": "new_agreement", "agreement_type": "Services (MSA)"}]}
    chat = SimpleNamespace(type_label=NDA, field_values={"agreement_type": "NDA"}, ai_triage=None,
                           description="", priority="Medium", department=None)
    assert wf._used_for_rank(nda_flow, chat) == 2
    assert wf._used_for_rank(msa_flow, chat) is None
    other = SimpleNamespace(type_label="Other", field_values={}, ai_triage=None, description="")
    assert wf._used_for_rank(nda_flow, other) is None


# --- answering after filing ------------------------------------------------------------------------

def _held(db, req: IntakeRequest, missing: list[str]) -> None:
    req.ai_triage = {**(req.ai_triage or {}), "needs_info": True,
                     "understanding": {**((req.ai_triage or {}).get("understanding") or {}), "missing_info": missing}}
    db.flush()


def test_answering_the_missing_info_clears_it_and_starts_the_workflow(db, me, monkeypatch):
    out = _file(db, me)
    req = db.get(IntakeRequest, out["id"])
    _held(db, req, ["Which paper", "NDA type"])
    started = []
    monkeypatch.setattr(IntakeService, "_maybe_autostart_workflow", lambda self, r, actor: started.append(r.id))

    res = ToolRuntime()._update_intake_request(db, payload=UpdateIntakeRequestInput(
        request_id=req.ref, missing_info_answers={"Which paper": "Our template", "NDA type": "Mutual"}), user=me)

    assert res["updated"] and res["needs_info"] is False and res["missing_info"] == []
    assert res["missing_info_before"] == ["Which paper", "NDA type"]
    assert started == [req.id]
    db.refresh(req)
    assert req.field_values["paper"] == "Our template"  # merged, not wiped
    assert req.field_values["missing_info_answers"]["NDA type"] == "Mutual"


def test_a_partial_answer_keeps_the_rest_missing_and_starts_nothing(db, me, monkeypatch):
    out = _file(db, me)
    req = db.get(IntakeRequest, out["id"])
    _held(db, req, ["Which paper", "NDA type"])
    started = []
    monkeypatch.setattr(IntakeService, "_maybe_autostart_workflow", lambda self, r, actor: started.append(r.id))
    res = ToolRuntime()._update_intake_request(db, payload=UpdateIntakeRequestInput(
        request_id=req.id, missing_info_answers={"Which paper": "Our template"}), user=me)
    assert res["missing_info"] == ["NDA type"] and res["needs_info"] is True and started == []


def test_an_update_in_words_or_with_nothing_is_refused_before_the_card(db, me):
    out = _file(db, me)
    rt = ToolRuntime()
    assert "YYYY-MM-DD" in rt._update_problem(db, payload=UpdateIntakeRequestInput(
        request_id=out["id"], needed_by="next Friday"), user=me)
    assert "nothing to change" in rt._update_problem(db, payload=UpdateIntakeRequestInput(request_id=out["id"]), user=me)


def test_someone_elses_request_cannot_be_read_or_updated(db, me):
    out = _file(db, me)
    stranger = User(org_id=me.org_id, email=f"s-{uuid.uuid4().hex[:8]}@example.com", full_name="Other",
                    hashed_password="hash", status="active")
    db.add(stranger)
    db.flush()
    with pytest.raises(HTTPException) as exc:
        ToolRuntime()._get_intake_request(db, payload=IntakeRequestRef(request_id=out["ref"]), user=stranger)
    assert exc.value.status_code == 404


# --- comments ---------------------------------------------------------------------------------------

def test_a_comment_is_saved_on_the_request_and_shows_in_its_status(db, me):
    out = _file(db, me)
    res = ToolRuntime()._add_request_comment(db, payload=AddRequestCommentInput(
        request_id=out["ref"], body="Mutual NDA, our template."), user=me)
    assert res["saved"] and db.get(IntakeComment, res["comment_id"]).body == "Mutual NDA, our template."
    status = ToolRuntime()._get_intake_request(db, payload=IntakeRequestRef(request_id=out["ref"]), user=me)
    assert status["latest_comments"][-1]["body"] == "Mutual NDA, our template."
    assert status["needed_by"] == SOON and status["counterparty"] == "Wipro"
    assert status["answers"]["nda_kind"] == "Mutual" and "counterparty_id" not in status["answers"]
    assert status["owner"] is None or status["owner"]["name"]


def test_a_blank_comment_is_refused(db, me):
    out = _file(db, me)
    with pytest.raises(HTTPException) as exc:
        IntakeService(db).add_comment(actor=me, request_id=out["id"], body="   ")
    assert exc.value.status_code == 422


def test_the_comment_routes_go_through_the_service(client, db_session):
    from app.core.deps import get_current_user
    from app.intake.dependencies import get_intake_service
    from app.main import app

    admin = db_session.scalar(select(User).where(User.email == "admin@example.com"))
    if admin is None:
        pytest.skip("needs the seeded admin")
    calls = []

    class Fake:
        def list_comments(self, *, actor, request_id):
            calls.append(("list", request_id))
            return []

        def add_comment(self, *, actor, request_id, body, http_request_id=None):
            calls.append(("add", request_id, body))
            return {"id": "c1", "request_id": request_id, "body": body, "visibility": "internal",
                    "author_user_id": actor.id, "author": "Admin", "created_at": "2026-12-08T10:00:00Z"}

    from app.core.config import settings

    base = f"{settings.api_v1_prefix}/intake/requests/r1/comments"
    app.dependency_overrides[get_current_user] = lambda: admin
    app.dependency_overrides[get_intake_service] = lambda: Fake()
    assert client.get(base).json() == []
    r = client.post(base, json={"body": "hello"})
    assert r.status_code == 201 and r.json()["id"] == "c1"
    assert client.post(base, json={"body": ""}).status_code == 422
    assert calls == [("list", "r1"), ("add", "r1", "hello")]


# --- the requester answers their own request (decided 2026-12-08) -----------------------------------

def _staff(db, me, monkeypatch, *perms):
    """A user whose permissions are exactly ``perms`` (stands in for a role); everyone else keeps their own."""
    u = User(org_id=me.org_id, email=f"s-{uuid.uuid4().hex[:8]}@example.com", full_name="Someone",
             hashed_password="hash", status="active")
    db.add(u)
    db.flush()
    real = User.permission_values
    monkeypatch.setattr(User, "permission_values",
                        property(lambda self: set(perms) if self.id == u.id else real.fget(self)))
    return u


def test_the_requester_answers_their_own_request_without_edit_rights(db, me, monkeypatch):
    """The person who raised the request knows the answers; they used to need intake:update to save them."""
    out = _file(db, me)
    req = db.get(IntakeRequest, out["id"])
    _held(db, req, ["Which paper"])
    monkeypatch.setattr(IntakeService, "_maybe_autostart_workflow", lambda self, r, actor: None)
    rt = ToolRuntime()
    payload = UpdateIntakeRequestInput(request_id=req.ref, missing_info_answers={"Which paper": "Our template"})
    assert rt._update_problem(db, payload=payload, user=me) is None
    assert rt._update_intake_request(db, payload=payload, user=me)["missing_info"] == []
    # and the page's route does the same through the service
    page = IntakeService(db).answer_request(actor=me, request_id=req.id, field_values={"nda_term": "5 years"})
    assert page["field_values"]["nda_term"] == "5 years" and page["field_values"]["paper"] == "Our template"


def test_the_requester_cannot_change_department_or_priority(db, me):
    out = _file(db, me)
    rt = ToolRuntime()
    for change in ({"priority": "Critical"}, {"department": "Finance"}):
        payload = UpdateIntakeRequestInput(request_id=out["id"], **change)
        assert "not its department or priority" in rt._update_problem(db, payload=payload, user=me)
        with pytest.raises(HTTPException) as exc:
            rt._update_intake_request(db, payload=payload, user=me)
        assert exc.value.status_code == 403


def test_someone_else_cannot_answer_a_request_they_did_not_raise(db, me, monkeypatch):
    out = _file(db, me)
    reader = _staff(db, me, monkeypatch, "intake:read", "intake:create")  # sees the queue, but may not edit
    payload = UpdateIntakeRequestInput(request_id=out["id"], answers={"nda_term": "5 years"})
    assert "cannot change that request" in ToolRuntime()._update_problem(db, payload=payload, user=reader)
    with pytest.raises(HTTPException) as exc:
        IntakeService(db).answer_request(actor=reader, request_id=out["id"], field_values={"nda_term": "5 years"})
    assert exc.value.status_code == 403


def test_a_closed_request_takes_no_answers(db, me):
    out = _file(db, me)
    db.get(IntakeRequest, out["id"]).status = "closed"
    db.flush()
    with pytest.raises(HTTPException) as exc:
        IntakeService(db).answer_request(actor=me, request_id=out["id"], missing_info_answers={"x": "y"})
    assert exc.value.status_code == 409
