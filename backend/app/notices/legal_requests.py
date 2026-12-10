"""Ask Legal from a notice (spec 018 A2.4): files a "Litigation Support" Legal Intake request
carrying the notice's files, reading, court record and deadlines. The notice stays open;
the request's own workflow ("Litigation Support") starts by itself."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.config import settings
from app.intake.agents import LITIGATION_SUPPORT
from app.intake.models import IntakeRequest
from app.notices import access, deadlines, history
from app.notices import schemas as s
from app.notices.court.models import CourtCase
from app.notices.models import Notice, NoticeCategory
from app.notices.service import NoticesService
from app.parties.models import LegalEntity
from app.workflows import service as wf

NEED_LABELS = {"advice": "Advice on what to do", "draft_reply": "Draft our reply",
               "represent": "Represent us at the hearing", "other": "Something else"}


def _description(db: Session, notice: Notice, payload: s.LegalRequestCreate) -> str:
    category = db.get(NoticeCategory, notice.category_id) if notice.category_id else None
    entity = db.get(LegalEntity, notice.legal_entity_id) if notice.legal_entity_id else None
    side = "Filed by us" if notice.raised_by == "us" else "Filed against us"
    lines = [f"From notice {notice.ref} ({side}): {notice.subject or 'Legal notice'}",
             f"Need: {NEED_LABELS[payload.need]}" + (f" · needed by {payload.needed_by}" if payload.needed_by else "")]
    if payload.note and payload.note.strip():
        lines += ["", payload.note.strip()]
    lines += ["", "--- What Aegis read ---",
              f"Category: {category.name if category else '-'}", f"Our entity: {entity.name if entity else '-'}",
              f"Other side: {notice.counterparty_name or '-'}", f"Notice date: {notice.notice_date or '-'}",
              f"Summary: {notice.summary or '-'}"]
    case = db.get(CourtCase, notice.court_case_id) if notice.court_case_id else None
    if case:
        lines += ["", "--- Court record ---", f"Court: {case.court_name or '-'}",
                  f"Case number: {case.case_number or '-'}",
                  f"CNR: {case.provider_case_id if case.is_official_cnr else '-'}",
                  f"Status: {case.status or '-'}", f"Stage: {case.stage or '-'}",
                  f"Next hearing: {case.next_hearing_date or '-'}"]
    live = deadlines.active_deadlines(notice)
    if live:
        lines += ["", "--- Deadlines ---"] + [f"{d.due_date} · {d.title or d.kind} · {d.source_label}" for d in live]
    lines += ["", f"Open the notice: {settings.app_base_url}/notices/{notice.id}"]
    return "\n".join(lines)


def file(db: Session, user: User, notice_id: str, payload: s.LegalRequestCreate) -> s.NoticeLegalRequest:
    svc = NoticesService(db)
    notice = svc._acting(user, notice_id)
    svc._open_only(notice)
    if payload.need == "other" and len((payload.note or "").strip()) < 3:
        raise HTTPException(422, "Say what you need.")
    fv = {"notice_id": notice.id, "notice_ref": notice.ref, "legal_need": payload.need}
    if payload.needed_by:
        fv["needed_by"] = payload.needed_by.isoformat()
    ticket = svc._file_request(
        user, notice, description=_description(db, notice, payload), priority=notice.priority or "Medium",
        attach=True, type_label=LITIGATION_SUPPORT, field_values=fv, attachments=payload.attachments,
        subject=f"{notice.ref}: {NEED_LABELS[payload.need]} — {notice.subject or 'Legal notice'}"[:200])
    notice = access.get_visible_notice(db, user, notice_id, for_update=True)  # re-read after the commit inside
    history.record(db, notice, action="notice.legal_request_filed", kind="legal_request_filed",
                   actor_user_id=user.id, body=f"Asked Legal: {NEED_LABELS[payload.need]} ({ticket['ref']})",
                   data={"intake_request_id": ticket["id"], "ref": ticket["ref"], "need": payload.need})
    db.commit()
    return _view(db, db.get(IntakeRequest, ticket["id"]))


def _view(db: Session, r: IntakeRequest, step: str | None = None) -> s.NoticeLegalRequest:
    fv = r.field_values or {}
    owner = db.get(User, r.assigned_to_user_id) if r.assigned_to_user_id else None
    needed = fv.get("needed_by")
    return s.NoticeLegalRequest(
        id=r.id, ref=r.ref, subject=r.subject, need=fv.get("legal_need") if fv.get("legal_need") in NEED_LABELS else None,
        needed_by=needed or None, status=r.status, stage=r.stage, step=step,
        owner=s.NamedRef(id=owner.id, name=owner.full_name) if owner else None, submitted_at=r.submitted_at)


def _current_step(db: Session, r: IntakeRequest) -> str | None:
    run = wf.get_run_for_request(db, request_id=r.id, org_id=r.org_id)
    if run is None or run.status not in ("running", "waiting"):
        return None
    steps = run.steps or []
    return (steps[run.current_index] or {}).get("name") if 0 <= run.current_index < len(steps) else None


def list_for(db: Session, user: User, notice_id: str) -> s.NoticeLegalRequests:
    notice = access.get_visible_notice(db, user, notice_id)
    rows = db.scalars(select(IntakeRequest).where(
        IntakeRequest.notice_id == notice.id, IntakeRequest.org_id == notice.org_id
    ).order_by(IntakeRequest.submitted_at.desc())).all()
    flow = wf.pinned_flow_for_type(db, org_id=notice.org_id, type_label=LITIGATION_SUPPORT)
    return s.NoticeLegalRequests(
        items=[_view(db, r, _current_step(db, r)) for r in rows],
        workflow_name=flow.name if flow else None,
        workflow_steps=[st.get("name") or "" for st in (flow.steps if flow else [])])
