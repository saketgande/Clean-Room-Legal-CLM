"""Ask Aegis tools over parties, approvals, renewals, notices and trademarks.

Each handler is a thin call into the service (or route function) the page itself uses, so a chat
action runs the same access checks, writes the same audit rows and refuses in the same words. Every
write answers with what changed and a link to the page. ``rt`` is the ToolRuntime, for its shared
resolvers (request refs, contract handles, people by name).
"""
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, status
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core import screen_access

_NO_REQUEST = SimpleNamespace(state=SimpleNamespace(request_id=None))


def _need(value: Any, what: str) -> Any:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"This action needs: {what}.")
    return value


def _screen(db: Session, user: User, screen: str, level: str) -> None:
    # The page's own screen-level gate (require_screen_level on the route).
    screen_access.assert_screen_level(db, user=user, screen_code=screen, min_level=level)


# ---- Parties ---------------------------------------------------------------------------------

_PARTY_FIELDS = {
    "counterparty": ("name", "jurisdiction", "address", "contact_email", "active"),
    "legal_entity": ("name", "jurisdiction", "registered_address", "authorised_signatory", "aliases", "active"),
}


def _party_brief(row: dict, kind: str) -> dict:
    return {"party_id": row["id"], "kind": kind, **{f: row.get(f) for f in _PARTY_FIELDS[kind]}}


def find_party(db: Session, *, payload, user: User) -> dict:
    from app.parties import service as parties

    rows = parties.search(db, actor=user, kind=payload.kind, q=payload.q,
                          include_inactive=payload.include_inactive, limit=25)
    return {"kind": payload.kind, "count": len(rows), "parties": [_party_brief(r, payload.kind) for r in rows]}


def save_party(db: Session, *, user: User, action: str, kind: str, party_id: str | None = None,
               **fields: Any) -> dict:
    """The one way chat adds or edits a party: save_party and create_intake_request's new counterparty
    both come here, through the register's own validation (CounterpartyIn: jurisdiction, email)."""
    from app.ai.tool_runtime import _as
    from app.parties import service as parties
    from app.parties.routes import CounterpartyIn, CounterpartyPatch, EntityIn, EntityPatch

    data = {k: v for k, v in fields.items() if k in _PARTY_FIELDS[kind] and v is not None}
    if action == "add":
        data.pop("active", None)
        model = CounterpartyIn if kind == "counterparty" else EntityIn
        row = parties.create(db, actor=user, kind=kind, payload=_as(model, data))
    else:
        _need(party_id, "party_id (from find_party)")
        if not data:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Say what to change.")
        model = CounterpartyPatch if kind == "counterparty" else EntityPatch
        row = parties.update(db, actor=user, kind=kind, record_id=party_id, payload=_as(model, data))
    out = {"saved": True, "action": action, "changed": sorted(data), **_party_brief(row, kind)}
    # The register lives on the Admin page, which only admins open.
    if kind == "legal_entity" or action == "update":
        out["link"] = "/admin"
    return out


# ---- Approvals -------------------------------------------------------------------------------

def _step(s: dict) -> dict:
    keep = ("approval_request_id", "step_order", "status", "approver_label", "due_at", "overdue",
            "decided_by", "approvals", "needed", "can_decide")
    return {k: s[k] for k in keep if k in s}


async def approval_chain(rt, db: Session, *, payload, user: User, session_id: str) -> dict:
    from app.approvals.routes import (
        ReassignPayload,
        reassign_approval,
        reassign_candidates,
    )
    from app.approvals.routes import approval_chain as contract_chain
    from app.approvals.service import ApprovalsService
    from app.intake.service import IntakeService

    if payload.request_id and not (payload.contract_id or payload.contract_handle):
        req = rt._resolve_request(db, payload.request_id, user)
        steps = IntakeService(db).get_approval_chain(actor=user, request_id=req.id)
        where = {"request_ref": req.ref, "link": f"/intake?open={req.id}"}
    else:
        contract = rt._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        steps = contract_chain(contract_id=contract.id, db=db, approvals_service=ApprovalsService(db),
                               current_user=user)["steps"]
        where = {"contract_id": contract.id, "link": f"/contracts/{contract.id}"}
    if payload.action == "view":
        return jsonable_encoder({**where, "steps": [_step(s) for s in steps],
                                 "note": None if steps else "No approval is set up or started for it yet."})

    approval_id = payload.approval_request_id or next(
        (s.get("approval_request_id") for s in steps if s.get("status") == "pending" and s.get("approval_request_id")), None)
    if not approval_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "No approval step is pending, so there is nothing to reassign.")
    target = rt._find_user(db, _need(payload.new_approver, "new_approver (name or email)"), user)
    svc = ApprovalsService(db)
    # The page's pick list: the same people the reassign route accepts (and its access checks).
    allowed = reassign_candidates(approval_request_id=approval_id, kind=payload.kind, db=db,
                                  approvals_service=svc, current_user=user)
    if target.id not in {c["id"] for c in allowed}:
        names = ", ".join(c.get("full_name") or c.get("email") or "" for c in allowed[:10]) or "nobody"
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"{target.full_name or target.email} cannot take this approval. It can go to: {names}.")
    approval = await reassign_approval(approval_request_id=approval_id,
                                       payload=ReassignPayload(to_user_id=target.id, kind=payload.kind),
                                       request=_NO_REQUEST, db=db, approvals_service=svc, current_user=user)
    return {**where, "reassigned": True, "approval_request_id": approval.id, "kind": payload.kind,
            "new_approver": target.full_name or target.email, "status": approval.status}


# ---- Renewals --------------------------------------------------------------------------------

def _renewal_row(rt, db: Session, payload, user: User, session_id: str):
    from app.renewals.models import RenewalEvent
    from app.renewals.routes import _get_renewal

    if payload.renewal_id:
        return _get_renewal(db, renewal_id=payload.renewal_id, current_user=user)
    contract = rt._resolve_contract(db, payload=payload, user=user, session_id=session_id)
    row = db.scalar(select(RenewalEvent).where(RenewalEvent.org_id == user.org_id,
                                               RenewalEvent.contract_id == contract.id)
                    .order_by(RenewalEvent.created_at.desc()))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No renewal is tracked for this contract.")
    return row


def _renewal_brief(row, title: str | None) -> dict:
    from app.renewals.service import serialize_renewal

    r = serialize_renewal(row, contract_title=title)
    keep = ("id", "contract_id", "contract_title", "expiration_date", "notice_date", "decision",
            "decision_note", "dates_status", "date_reason")
    return {**{k: r[k] for k in keep}, "renewal_id": r["id"], "link": "/renewals"}


async def decide_renewal(rt, db: Session, *, payload, user: User, session_id: str) -> dict:
    from app.contracts.models import Contract
    from app.renewals.service import RenewalsService

    row = _renewal_row(rt, db, payload, user, session_id)
    title = db.scalar(select(Contract.title).where(Contract.id == row.contract_id))
    svc = RenewalsService(db)
    if payload.action == "recommend":
        rec = await run_in_threadpool(svc.get_recommendation, row=row, org_id=user.org_id)
        return jsonable_encoder({**_renewal_brief(row, title), "recommendation": rec})
    if payload.action == "decide":
        row = svc.decide_renewal(row=row, decision=_need(payload.decision, "decision (renew, terminate or renegotiate)"),
                                 note=payload.note, current_user=user, request_id=None)
        return {**_renewal_brief(row, title), "decided": True}
    row = svc.confirm_dates(row=row, expiration_date=payload.expiration_date, notice_date=payload.notice_date,
                            current_user=user, request_id=None, no_end_date=payload.no_end_date)
    return {**_renewal_brief(row, title), "dates_confirmed": True}


# ---- Notices ---------------------------------------------------------------------------------

def _notice_out(d, **extra) -> dict:
    return jsonable_encoder({
        "notice_id": d.id, "ref": d.ref, "status": d.status, "direction": d.direction, "subject": d.subject,
        "owner": d.owner.name if d.owner else None, "legal_hold": d.legal_hold,
        "next_deadline": d.next_deadline.due_date if d.next_deadline else None,
        "link": f"/notices/{d.id}", **extra})


def _by_name_or_id(db: Session, model, org_id: str, value: str, label: str, *, key: bool = False):
    from sqlalchemy import func, or_

    v = value.strip()
    conds = [model.id == v, func.lower(model.name) == v.lower()] + ([model.key == v.lower()] if key else [])
    rows = db.scalars(select(model).where(model.org_id == org_id, or_(*conds)).limit(2)).all()
    if len(rows) != 1:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No single {label} matches '{value}'.")
    return rows[0]


async def log_notice(db: Session, *, payload, user: User) -> dict:
    from app.notices import schemas as ns
    from app.notices.models import NoticeCategory
    from app.notices.registration import IncomingFile, check_incoming_file, register_notice
    from app.notices.service import NoticesService
    from app.parties.models import LegalEntity

    _screen(db, user, "notices", "ADD")
    svc = NoticesService(db)
    if payload.direction == "incoming":
        # Chat has no file upload, so the pasted text is the notice's document (as an emailed notice's
        # body is); it is read like any upload. A scan or PDF goes through the Notices page.
        body = _need(payload.text, "text (the notice as pasted)").encode("utf-8")
        mime = check_incoming_file("notice.txt", "text/plain", body)
        notice = await run_in_threadpool(
            register_notice, db, org_id=user.org_id, actor_user_id=user.id, direction="received", source="upload",
            files=[IncomingFile("notice.txt", mime, body, "original")],
            received_via=_need(payload.received_via, "received_via"), received_on=_need(payload.received_on, "received_on"),
            served_on=payload.served_on)
        return _notice_out(svc.serialize_detail(user, notice), logged=True,
                           note="It is being read now for its parties, dates and deadlines.")
    entity = _by_name_or_id(db, LegalEntity, user.org_id, _need(payload.legal_entity, "legal_entity"), "legal entity")
    cat = _by_name_or_id(db, NoticeCategory, user.org_id, _need(payload.category, "category"), "category", key=True)
    deadline = None
    if payload.reply_by:
        deadline = ns.DeadlineEntry(due_date=payload.reply_by, title=payload.reply_title or "Reply due")
    from app.ai.tool_runtime import _as

    create = _as(ns.NoticeOutgoingCreate, {
        "subject": payload.subject, "counterparty_name": payload.counterparty_name, "legal_entity_id": entity.id,
        "category_id": cat.id, "notice_date": payload.notice_date, "summary": payload.summary,
        "priority": payload.priority, "reply_deadline": deadline})
    return _notice_out(svc.create_outgoing(user, create), logged=True)


def notice_action(rt, db: Session, *, payload, user: User) -> dict:
    from app.ai.tool_runtime import _as
    from app.notices import schemas as ns
    from app.notices.service import NoticesService

    svc, nid, a = NoticesService(db), payload.notice_id, payload.action
    if a != "legal_hold":  # the legal-hold route is admin-only, with no screen gate
        _screen(db, user, "notices", "VIEW")
    if a == "acknowledge":
        d = svc.acknowledge(user, nid, channel="web")
    elif a == "reassign":
        owner = rt._find_user(db, _need(payload.owner, "owner (name, email or 'me')"), user)
        d = svc.reassign(user, nid, ns.ReassignRequest(owner_user_id=owner.id, team_id=payload.team_id,
                                                        reason=payload.reason))
    elif a == "escalate":
        d = svc.escalate(user, nid, _as(ns.EscalateRequest, {"reason": payload.reason}))
    elif a == "not_ours":
        d = svc.not_ours(user, nid, _as(ns.ReasonRequest, {"reason": payload.reason}))
    elif a == "legal_hold":
        d = svc.set_legal_hold(user, nid, ns.LegalHoldRequest(on=_need(payload.on, "on (true or false)")))
    elif a == "move_to_intake":
        d = svc.move_to_intake(user, nid, ns.NoteRequest(note=payload.note))
    elif a == "close":
        d = svc.close(user, nid, ns.NoteRequest(note=payload.note))
    else:
        d = svc.mark_sent(user, nid, ns.MarkSentRequest(sent_on=_need(payload.sent_on, "sent_on")))
    extra = {"done": a}
    if a == "move_to_intake" and d.intake_request:
        extra["request"] = jsonable_encoder(d.intake_request)
    return _notice_out(d, **extra)


def _deadline(x) -> dict:
    return {"deadline_id": x.id, "kind": x.kind, "state": x.state, "title": x.title, "due_date": x.due_date,
            "source": x.source_label, "needs_confirmation": x.needs_confirmation}


def _hearing(h) -> dict:
    return {"hearing_id": h.id, "hearing_date": h.hearing_date, "purpose": h.purpose, "outcome": h.outcome,
            "result": h.result, "next_date": h.next_date, "outcome_due": h.outcome_due}


def notice_dates(db: Session, *, payload, user: User) -> dict:
    from app.ai.tool_runtime import _as
    from app.notices import access, hearings
    from app.notices import schemas as ns
    from app.notices.service import NoticesService

    svc, nid, a = NoticesService(db), payload.notice_id, payload.action
    _screen(db, user, "notices", "EDIT" if a == "add_hearing" else "VIEW")
    if a in ("list", "add_hearing", "hearing_outcome"):
        notice = access.get_visible_notice(db, user, nid, for_update=a != "list")
        if a == "add_hearing":
            hearings.add(db, user, notice, _as(ns.HearingCreate, {"hearing_date": payload.hearing_date,
                                                                  "purpose": payload.purpose}))
            db.commit()
        elif a == "hearing_outcome":
            hearings.record_outcome(db, user, notice, _need(payload.hearing_id, "hearing_id (from list)"),
                                    _as(ns.OutcomeRequest, {"outcome": payload.outcome, "result": payload.result,
                                                            "next_date": payload.next_date, "note": payload.note}))
            db.commit()
        hl = hearings.list_for(db, user, notice)
        d = svc.get_detail(user, nid)
        return _notice_out(d, done=a, deadlines=[_deadline(x) for x in d.deadlines if x.state == "active"],
                           hearings=[_hearing(h) for h in hl.upcoming + hl.past])
    if a == "add_deadline":
        d = svc.add_deadline(user, nid, _as(ns.DeadlineCreate, {"due_date": payload.due_date, "title": payload.title}))
    else:
        did = _need(payload.deadline_id, "deadline_id (from list)")
        if a == "confirm_deadline":
            d = svc.confirm_deadline(user, nid, did)
        elif a == "replace_deadline":
            d = svc.replace_deadline(user, nid, did, _as(ns.DeadlineReplace, {"due_date": payload.due_date,
                                                                              "note": payload.note}))
        else:
            d = svc.cancel_deadline(user, nid, did, _as(ns.ReasonRequest, {"reason": payload.reason}))
    return _notice_out(d, done=a, deadlines=[_deadline(x) for x in d.deadlines if x.state == "active"])


def notice_response(db: Session, *, payload, user: User) -> dict:
    from app.ai.tool_runtime import _as
    from app.notices import schemas as ns
    from app.notices.service import NoticesService

    svc = NoticesService(db)
    if payload.action == "draft":
        d = svc.draft_reply(user, payload.notice_id)
        return {**_notice_out(d), "drafted": True, "response": d.draft_reply}
    d = svc.record_response(user, payload.notice_id, _as(ns.ResponseRecord, {
        "summary": payload.summary, "responded_on": payload.responded_on}))
    return _notice_out(d, response_recorded=True, responded_on=d.responded_on)


# ---- Trademarks ------------------------------------------------------------------------------

def _tm_brief(t) -> dict:
    return {"trademark_id": t.id, "name": t.name, "status": t.status, "jurisdiction": t.jurisdiction,
            "link": f"/trademarks/{t.id}"}


def _tm_service(db: Session):
    from app.trademarks.service import TrademarksService

    return TrademarksService(db)


def find_trademarks(db: Session, *, payload, user: User) -> dict:
    from sqlalchemy import func

    from app.trademarks.models import Trademark
    from app.trademarks.schemas import TrademarkResponse

    svc, a = _tm_service(db), payload.action
    if a == "get":
        t = svc.get_trademark_for_user(trademark_id=_need(payload.trademark_id, "trademark_id"), user=user)
        r = TrademarkResponse.model_validate(t).model_dump()
        keep = ("name", "description", "status", "trademark_type", "jurisdictions", "nice_class", "goods_services",
                "filed_on", "renewal_due_on", "workflow_state", "application_number", "decision", "case")
        return jsonable_encoder({**_tm_brief(t), **{k: r.get(k) for k in keep}})
    if a == "calendar":
        cal = svc.list_portfolio_renewals(org_id=user.org_id)
        return jsonable_encoder({"total_with_dates": cal.total_with_dates, "overdue": cal.overdue_count,
                                 "due_next_90_days": cal.due_next_90d, "renewals": cal.records[:25],
                                 "link": "/trademarks/calendar"})
    if a == "at_risk":
        rows = svc.list_at_risk(org_id=user.org_id)
        return {"count": len(rows), "trademarks": [_tm_brief(t) for t in rows[:50]], "link": "/trademarks/reports"}
    if a == "stats":
        return {**jsonable_encoder(svc.portfolio_stats(org_id=user.org_id)), "link": "/trademarks/reports"}
    stmt = select(Trademark).where(Trademark.org_id == user.org_id, Trademark.deleted_at.is_(None))
    if (payload.q or "").strip():
        stmt = stmt.where(func.lower(Trademark.name).contains(payload.q.strip().lower()))
    rows = db.scalars(stmt.order_by(Trademark.updated_at.desc()).limit(25)).all()
    return {"count": len(rows), "trademarks": [_tm_brief(t) for t in rows]}


def file_trademark(db: Session, *, payload, user: User) -> dict:
    from app.trademarks.schemas import IntakeSubmitRequest

    _screen(db, user, "trademarks", "ADD")
    t = _tm_service(db).create_trademark_from_intake(user=user, payload=IntakeSubmitRequest(**payload.model_dump()))
    case = getattr(t, "case", None)
    return jsonable_encoder({**_tm_brief(t), "filed": True, "clearance_case": case})


async def trademark_clearance(db: Session, *, payload, user: User) -> dict:
    from app.trademarks.schemas import (
        ClassSuggestionRequest,
        ExplainConflictRequest,
        SearchSimilarRequest,
    )

    svc, a = _tm_service(db), payload.action
    if a == "similar":
        _screen(db, user, "trademarks", "VIEW")
        res = await run_in_threadpool(svc.search_similar, user=user, request=SearchSimilarRequest(
            trademark_name=payload.mark, description=payload.description or "",
            jurisdictions=payload.jurisdictions, nice_class_hint=payload.nice_class_hint))
        sources = {}
        for key, src in res.sources.items():
            if src.status == "not_configured":
                sources[key] = {"status": "not set up", "results": []}
            else:
                sources[key] = {"status": src.status, "count": len(src.results), "results": src.results[:10],
                                **({"error": src.error_message} if src.error_message else {})}
        return jsonable_encoder({"mark": payload.mark, "summary": res.summary, "sources": sources,
                                 "query_id": res.query_id})
    try:
        if a == "explain_conflict":
            out = await svc.explain_conflict(org_id=user.org_id, user_id=user.id, request=ExplainConflictRequest(
                trademark_name=payload.mark, description=payload.description,
                source=_need(payload.source, "source (from similar)"),
                conflict_name=_need(payload.conflict_name, "conflict_name (from similar)"),
                jurisdiction=payload.jurisdiction, status=payload.status, match_score=payload.match_score))
            return {"mark": payload.mark, "conflict": payload.conflict_name, "explanation": out.explanation}
        out = await svc.suggest_nice_class(org_id=user.org_id, user_id=user.id, request=ClassSuggestionRequest(
            name=payload.mark, description=payload.description or ""))
        return {"mark": payload.mark, "nice_class": out.nice_class, "heading": out.heading, "reasoning": out.reasoning}
    except HTTPException:
        raise
    except Exception:
        # A switched-off or failing AI step answers in words, as the page's 502 does.
        return {"status": "unavailable", "message": "The AI step for this check is not available right now."}


# ---- Across modules ---------------------------------------------------------------------------

SEARCH_KINDS = ("requests", "contracts", "notices", "trademarks", "parties")


def search_everything(db: Session, *, payload, user: User) -> dict:
    """One name across the modules, each searched with its own access filter (no new index)."""
    from sqlalchemy import or_

    from app.ai.related import _Scope
    from app.ai.tool_runtime import _like_contains
    from app.contracts.access import accessible_contract_filter
    from app.contracts.models import Contract
    from app.intake.models import IntakeRequest
    from app.intake.service import _accessible, _outside_clearance_cases
    from app.notices.access import visible_filter
    from app.notices.models import Notice
    from app.parties import service as parties
    from app.trademarks.models import Trademark

    q = payload.q.strip()
    like, n = _like_contains(q), payload.limit
    sc = _Scope(db, user)
    allowed = {"requests": sc.requests, "contracts": sc.contracts, "notices": sc.notices,
               "trademarks": sc.trademarks, "parties": sc.parties}
    wanted = payload.kinds or list(SEARCH_KINDS)
    hits: dict[str, list[dict]] = {}
    for kind in wanted:
        if not allowed[kind]:
            continue
        if kind == "requests":
            rows = db.scalars(select(IntakeRequest).where(
                _accessible(user), _outside_clearance_cases(),
                or_(IntakeRequest.ref.ilike(like, escape="\\"), IntakeRequest.subject.ilike(like, escape="\\"),
                    IntakeRequest.description.ilike(like, escape="\\")))
                .order_by(IntakeRequest.submitted_at.desc()).limit(n)).all()
            hits[kind] = [{"kind": "request", "id": r.id, "title": f"{r.ref} {r.subject or r.type_label}",
                           "snippet": (r.description or "")[:120], "status": r.status,
                           "link": f"/intake?open={r.id}"} for r in rows]
        elif kind == "contracts":
            rows = db.scalars(select(Contract).where(
                Contract.org_id == user.org_id, Contract.deleted_at.is_(None), accessible_contract_filter(user),
                or_(Contract.title.ilike(like, escape="\\"), Contract.counterparty_name.ilike(like, escape="\\")))
                .order_by(Contract.updated_at.desc()).limit(n)).all()
            hits[kind] = [{"kind": "contract", "id": c.id, "title": c.title,
                           "snippet": " · ".join(x for x in (c.counterparty_name, c.contract_type) if x),
                           "status": c.lifecycle_stage, "link": f"/contracts/{c.id}"} for c in rows]
        elif kind == "notices":
            rows = db.scalars(select(Notice).where(
                visible_filter(db, user),
                or_(Notice.ref.ilike(like, escape="\\"), Notice.subject.ilike(like, escape="\\"),
                    Notice.counterparty_name.ilike(like, escape="\\")))
                .order_by(Notice.created_at.desc()).limit(n)).all()
            hits[kind] = [{"kind": "notice", "id": x.id, "title": f"{x.ref} {x.subject or ''}".strip(),
                           "snippet": x.counterparty_name or "", "status": x.status,
                           "link": f"/notices/{x.id}"} for x in rows]
        elif kind == "trademarks":
            rows = db.scalars(select(Trademark).where(
                Trademark.org_id == user.org_id, Trademark.deleted_at.is_(None),
                or_(Trademark.name.ilike(like, escape="\\"), Trademark.application_number.ilike(like, escape="\\")))
                .order_by(Trademark.updated_at.desc()).limit(n)).all()
            hits[kind] = [{"kind": "trademark", "id": t.id, "title": t.name,
                           "snippet": " · ".join(x for x in (t.jurisdiction, t.nice_class and f"class {t.nice_class}") if x),
                           "status": t.status, "link": f"/trademarks/{t.id}"} for t in rows]
        else:
            rows = [(k, r) for k in ("counterparty", "legal_entity")
                    for r in parties.search(db, actor=user, kind=k, q=q, limit=n)][:n]
            hits[kind] = [{"kind": k, "id": r["id"], "title": r["name"], "snippet": r.get("jurisdiction") or "",
                           "status": "active" if r.get("active") else "inactive"} for k, r in rows]
    skipped = [k for k in wanted if not allowed[k]]
    return {"q": q, "total": sum(len(v) for v in hits.values()), "results": hits,
            **({"not_searched": {k: "no access" for k in skipped}} if skipped else {})}


def get_related(db: Session, *, payload, user: User) -> dict:
    from app.ai.related import related

    return jsonable_encoder(related(db, user, kind=payload.kind, record_id=payload.id))


def legal_dashboard(db: Session, *, payload, user: User) -> dict:
    """The manager's view from the summaries the pages already compute; a section the user's
    permissions don't cover is left out and named, never shown partly."""
    from datetime import timedelta

    from sqlalchemy import func

    from app.ai.related import _Scope
    from app.contracts.access import accessible_contract_filter
    from app.contracts.models import Contract
    from app.core.database import utcnow
    from app.core.rbac import has_permission
    from app.intake.models import IntakeRequest, IntakeTeam, IntakeTeamMember
    from app.intake.service import IntakeService
    from app.notices.service import NoticesService
    from app.obligations.service import ObligationsService
    from app.renewals.models import RenewalEvent

    perms, sc = user.permission_values, _Scope(db, user)
    since = utcnow() - timedelta(days=payload.period_days)
    out: dict[str, Any] = {"period_days": payload.period_days}
    omitted: dict[str, str] = {}

    # Requests: the SLA page's own summary (intake:read, the tool's own permission).
    sla = IntakeService(db).sla_ops_summary(org_id=user.org_id)
    workload = sla["workload"]
    if payload.team_id:
        team = db.get(IntakeTeam, payload.team_id)
        if team is None or team.org_id != user.org_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Team not found")
        members = set(db.scalars(select(IntakeTeamMember.user_id).where(
            IntakeTeamMember.team_id == team.id, IntakeTeamMember.active.is_(True))))
        workload = [w for w in workload if w["user_id"] in members]
        out["team"] = team.name
    by_type = db.execute(select(IntakeRequest.type_label, func.count()).where(
        IntakeRequest.org_id == user.org_id, IntakeRequest.submitted_at >= since)
        .group_by(IntakeRequest.type_label).order_by(func.count().desc())).all()
    out["requests"] = {k: sla[k] for k in ("open_total", "on_track", "at_risk", "overdue", "paused", "escalated",
                                           "breaches_7d", "oldest_open")}
    out["requests"] |= {"workload": [{"name": w["name"], "open": w["open"], "overdue": w["overdue"]} for w in workload],
                        "filed_in_period_by_type": {t: c for t, c in by_type}, "link": "/sla"}

    if sc.notices:
        s = NoticesService(db).summary(user)
        out["notices"] = {"open": s.tabs.open, "due_this_week": s.due_this_week, "overdue": s.overdue,
                          "unacknowledged": s.unacknowledged, "unassigned": s.unassigned,
                          "hearings_this_month": s.hearings_this_month, "link": "/notices"}
    else:
        omitted["notices"] = "needs notice access"
    if has_permission(perms, "obligation:read"):
        out["obligations"] = {**ObligationsService(db).summary(user=user), "link": "/obligations"}
    else:
        omitted["obligations"] = "needs obligation:read"
    if sc.contracts:
        open_to_user = (Contract.org_id == user.org_id, Contract.deleted_at.is_(None), accessible_contract_filter(user))
        out["contracts_by_stage"] = dict(db.execute(select(Contract.lifecycle_stage, func.count()).where(
            *open_to_user).group_by(Contract.lifecycle_stage)).all())
        horizon = utcnow().date() + timedelta(days=payload.period_days)
        rows = db.execute(select(RenewalEvent, Contract.title).join(Contract, Contract.id == RenewalEvent.contract_id)
                          .where(*open_to_user, RenewalEvent.decision == "undecided",
                                 func.coalesce(RenewalEvent.notice_date, RenewalEvent.expiration_date) <= horizon,
                                 func.coalesce(RenewalEvent.notice_date, RenewalEvent.expiration_date) >= utcnow().date())
                          .order_by(func.coalesce(RenewalEvent.notice_date, RenewalEvent.expiration_date))).all()
        out["renewals_coming_up"] = {"count": len(rows), "link": "/renewals", "next": [
            {"contract": t, "contract_id": r.contract_id, "notice_date": r.notice_date,
             "expiration_date": r.expiration_date} for r, t in rows[:10]]}
    else:
        omitted["contracts"] = omitted["renewals"] = "needs contract:read"
    if sc.trademarks:
        tm = _tm_service(db)
        out["trademarks"] = {**jsonable_encoder(tm.portfolio_stats(org_id=user.org_id)),
                             "at_risk": len(tm.list_at_risk(org_id=user.org_id)), "link": "/trademarks/reports"}
    else:
        omitted["trademarks"] = "needs trademark:read"
    if omitted:
        out["omitted"] = omitted
    return jsonable_encoder(out)
