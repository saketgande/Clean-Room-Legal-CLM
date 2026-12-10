"""The Legal notice request in Legal Intake (Anand's Notices flow, 2026-12-09).

The front desk files only where the notice came from, the state and the scan; Aegis reads the rest after
filing. Guards: a filing with no state passing; the reading writing a date the notice never prints, a
department that is not one of our teams, or a reply date estimated from months; an unreadable notice being
routed on a guess; the workflow losing its form pick or sending Legal's rejection to the wrong step; and a
step landing on nobody when the department is unknown."""

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.ai.schemas import NoticeReadingOutput
from app.intake import notice_intake
from app.intake.agreement_forms import form_fields
from app.intake.service import _validate_field_values
from app.workflows import service
from app.workflows.contract_library import CONTRACT_FLOWS

_FILED = {"request_form": "legal_notice", "notice_source": "Received at the gate", "notice_state": "Maharashtra"}
_TEXT = ("KAPOOR & MEHTA ASSOCIATES  Date: 04 December 2026  To, The Managing Director, Aegis Pharma Ltd  "
         "Subject: LEGAL NOTICE FOR RECOVERY OF OUTSTANDING DUES  ... pay within FIFTEEN (15) DAYS from receipt.")


def test_the_desk_files_only_source_and_state_and_both_are_required():
    fields = form_fields("legal_notice")
    assert [f.key for f in fields] == ["notice_source", "notice_state"]
    assert _validate_field_values(fields, dict(_FILED))["notice_state"] == "Maharashtra"
    with pytest.raises(HTTPException):
        _validate_field_values(fields, {k: v for k, v in _FILED.items() if k != "notice_state"})


def _output(**over):
    def s(v):
        return {"value": v, "confidence": "high"}

    base = {"counterparty_name": s("Shree Balaji Precision Castings Pvt. Ltd."), "notice_date": s("2026-12-04"),
            "addressed_to": s("The Managing Director, Aegis Pharma Ltd"), "summary": s("A demand for unpaid invoices."),
            "subject": s("Legal notice for recovery of outstanding dues"), "department": s("finance"),
            "notice_kind": s("private"),
            "deadline": {"facts": {"stated": True, "period_count": 15, "period_unit": "days", "runs_from": "other",
                                   "quote": "pay within FIFTEEN (15) DAYS from receipt"}, "confidence": "high"}}
    return NoticeReadingOutput.model_validate({**base, **over})


def test_the_reading_keeps_only_checked_details():
    got = notice_intake.details(_output(), text=_TEXT, teams=["Finance", "Legal Counsel"],
                                received_on=date(2026, 12, 9))
    assert got["department"] == "Finance"  # matched to the team's own spelling
    assert (got["letter_date"], got["notice_kind"]) == ("2026-12-04", "Private")
    assert got["reply_due"] == "2026-12-24"  # 15 days counted by code from the day it was filed
    odd = notice_intake.details(_output(notice_date={"value": "2026-11-30", "confidence": "high"},
                                        department={"value": "Marketing", "confidence": "high"}),
                                text=_TEXT, teams=["Finance"], received_on=date(2026, 12, 9))
    assert "letter_date" not in odd  # not printed in the notice
    assert "department" not in odd  # not one of our teams
    assert "Reply due by: 24 Dec 2026 (counted by Aegis, check it)" in notice_intake.describe(got)


def test_a_reply_period_in_months_is_left_for_a_person():
    assert notice_intake.reply_due({"stated": True, "period_count": 1, "period_unit": "months"},
                                   date(2026, 12, 9)) is None
    assert notice_intake.reply_due({"stated": True, "explicit_date": "2026-12-20"}, date(2026, 12, 9)) == "2026-12-20"


class _ReadDB:
    def __init__(self, req):
        self.req, self.lists = req, [[None, "  "], [SimpleNamespace(name="Finance")], []]

    def scalars(self, _stmt):
        return self.lists.pop(0)

    def get(self, _model, _key):
        return self.req


def test_an_unreadable_notice_says_why_and_names_no_department(monkeypatch):
    events = []
    monkeypatch.setattr(notice_intake, "write_timeline_event", lambda db, **kw: events.append(kw))
    req = SimpleNamespace(id="r1", org_id="o1", field_values=dict(_FILED), submitted_at=datetime(2026, 12, 9),
                          created_at=None, subject="Legal notice", description="")
    notice_intake.read_into_request(_ReadDB(req), req, actor_id="u1")
    assert req.field_values["_notice_read"]["status"] == "failed"
    assert "notice_department" not in req.field_values
    assert req.description.startswith("Aegis could not read the notice")
    assert events and events[0]["event_type"] == "intake.notice_read"


def test_the_workflow_is_picked_by_the_form_and_legal_sends_back_to_correspondence():
    flow = next(f for f in CONTRACT_FLOWS if f["name"] == "Legal notice")
    assert flow["used_for"] == [{"form": "legal_notice", "agreement_type": None}]
    steps = flow["steps"]
    for s in (s for s in steps if s["type"] == "human_task"):
        assert (s["config"]["assign_by"], s["config"]["team_field"]) == ("Department on the request",
                                                                        "notice_department")
    verify = next(s for s in steps if s["name"] == "Legal verification")
    assert steps[verify["config"]["return_to"]]["name"] == "Correspondence & outcome"


class _AssignDB:
    def __init__(self, req, team_id):
        self.req, self.team_id = req, team_id

    def get(self, _model, key):
        return self.req if key == "r1" else SimpleNamespace(id=key, org_id="o1")

    def scalars(self, _stmt):
        return SimpleNamespace(first=lambda: self.team_id)


def _assign(monkeypatch, department, team_id):
    picked = []
    monkeypatch.setattr("app.intake.teams.pick_from_pool",
                        lambda db, team_id: picked.append(team_id) or SimpleNamespace(user_id="member-1"))
    monkeypatch.setattr("app.jobs.tasks.notify_workflow_step_team", SimpleNamespace(apply_async=lambda **kw: None))
    fv = {**_FILED, **({"notice_department": department} if department else {})}
    req = SimpleNamespace(id="r1", org_id="o1", field_values=fv, requester_user_id="desk", assigned_to_user_id="owner")
    sr = SimpleNamespace(id="sr1", step_name="Acknowledge & classify", result=None, assignee_user_id=None, team_id=None)
    service._assign_step(_AssignDB(req, team_id), run=SimpleNamespace(org_id="o1", request_id="r1", flow_name="x"),
                         sr=sr, cfg={"assign_by": "Department on the request", "team_field": "notice_department"})
    return sr, picked


def test_the_department_team_takes_the_step(monkeypatch):
    sr, picked = _assign(monkeypatch, "Finance", "finance-team")
    assert picked == ["finance-team"] and (sr.team_id, sr.assignee_user_id) == ("finance-team", "member-1")


def test_no_department_falls_back_to_the_owner_not_nobody(monkeypatch):
    sr, picked = _assign(monkeypatch, None, None)
    assert picked == [] and sr.assignee_user_id == "owner"
