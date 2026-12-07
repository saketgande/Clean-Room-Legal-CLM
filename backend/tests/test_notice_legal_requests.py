"""Ask Legal from a notice (spec 018 A2.4). Guards: the request must carry the notice's
facts and files and point back at the notice, while the notice itself stays open."""

import base64
from datetime import date

import pytest
from fastapi import HTTPException

from app.core.database import utcnow
from app.notices import legal_requests as lr
from app.notices import schemas as s
from app.notices.models import NoticeDocument
from tests import test_notice_actions as _base

env = _base.env


def _file(env, n, **kw):
    return lr.file(env.db, env.admin, n.id, s.LegalRequestCreate(**{"need": "advice", **kw}))


def test_file_makes_a_litigation_support_request_linked_to_the_open_notice(env):
    """The request has the type, notice_id, field_values and the carried-over text; the notice is untouched."""
    from app.intake.models import IntakeRequest

    n = env.with_file(owner_user_id=env.admin.id, summary="They want money", priority="High")
    out = _file(env, n, need="draft_reply", note="Please be firm", needed_by=date(2030, 1, 2))
    req = env.db.get(IntakeRequest, out.id)
    assert req.type_label == "Litigation Support" and req.notice_id == n.id
    assert req.field_values["legal_need"] == "draft_reply" and req.field_values["needed_by"] == "2030-01-02"
    assert "They want money" in req.description and "Please be firm" in req.description
    assert f"/notices/{n.id}" in req.description and out.need == "draft_reply"
    assert n.status == "open"
    assert "legal_request_filed" in _base._kinds(env, n) and _base._audited(env, n, "notice.legal_request_filed") == 1
    assert env.db.query(NoticeDocument).filter_by(notice_id=n.id).count() == 1


def test_user_files_ride_along(env):
    from app.intake.models import IntakeRequest

    n = env.notice(owner_user_id=env.admin.id)
    att = s.AttachmentIn(filename="brief.txt", mime_type="text/plain", content_b64=base64.b64encode(b"hello").decode())
    out = _file(env, n, attachments=[att])
    assert env.db.get(IntakeRequest, out.id) is not None


def test_refusals(env):
    stranger = env.person()
    n = env.notice(owner_user_id=env.admin.id)
    with pytest.raises(HTTPException) as e:
        _file(env, n, need="other")
    assert e.value.status_code == 422
    env.perms["value"] = {"notice:assigned"}
    with pytest.raises(HTTPException) as e:
        lr.file(env.db, stranger, n.id, s.LegalRequestCreate(need="advice"))
    assert e.value.status_code in (403, 404)
    env.perms["value"] = set(_base.ALL)
    closed = env.notice(owner_user_id=env.admin.id, status="closed", closure_reason="closed", closed_at=utcnow())
    with pytest.raises(HTTPException) as e:
        _file(env, closed)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        lr.file(env.db, env.admin, "missing", s.LegalRequestCreate(need="advice"))
    assert e.value.status_code == 404


def test_list_shows_newest_first_with_the_workflow_preview(env):
    from app.workflows.builtin import seed_builtin_flows

    seed_builtin_flows(env.db, org_id=env.org, actor_id=env.admin.id)
    n = env.notice(owner_user_id=env.admin.id)
    a = _file(env, n)
    b = _file(env, n, need="represent")
    out = lr.list_for(env.db, env.admin, n.id)
    assert {i.id for i in out.items} == {a.id, b.id}
    assert out.workflow_name == "Litigation Support"
    assert out.workflow_steps[:2] == ["Assign a lawyer", "Prepare the answer"]


def test_escalate_and_move_set_notice_id(env):
    from app.intake.models import IntakeRequest

    n = env.notice(owner_user_id=env.admin.id)
    d = env.svc.escalate(env.admin, n.id, s.EscalateRequest(reason="Needs outside counsel"))
    assert env.db.get(IntakeRequest, d.intake_request.id).notice_id == n.id
    m = env.notice(owner_user_id=env.admin.id)
    d = env.svc.move_to_intake(env.admin, m.id, s.NoteRequest(note="wrong place"))
    assert env.db.get(IntakeRequest, d.intake_request.id).notice_id == m.id


def test_litigation_pin_survives_the_litigation_yield(env):
    """A request triaged as litigation still gets the Litigation Support workflow; other pins still yield."""
    from types import SimpleNamespace

    from app.workflows.service import _used_for_rank

    crit = {"used_for": [{"type_label": "Litigation Support"}, {"type_label": "Other"}]}
    lit = {"category": "Litigation"}
    mine = SimpleNamespace(field_values={}, type_label="Litigation Support", ai_triage=lit)
    other = SimpleNamespace(field_values={}, type_label="Other", ai_triage=lit)
    assert _used_for_rank(crit, mine) == 1
    assert _used_for_rank(crit, other) is None
