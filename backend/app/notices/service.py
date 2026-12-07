"""Notices service (spec 018): list, detail, and every action on a notice.

Routes stay thin and call these methods; each mutation goes through `history.record`
(audit row + timeline event in the caller's transaction) and commits once.
Visibility is `access.get_visible_notice` (404 for anything the caller may not see);
acting needs `access.require_act` (403 unless owner or `notice:update`).
"""

from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, case, exists, func, or_, select, update
from sqlalchemy.orm import Session

from app.auth.models import User
from app.contract_files.models import StorageObject
from app.core.database import utcnow
from app.core.enums import UserStatus
from app.intake.models import IntakeRequest, IntakeTeam, IntakeTeamMember
from app.integrations.storage import storage_service
from app.notices import (
    access,
    boards,
    case_status,
    checks,
    deadlines,
    departments,
    hearings,
    history,
    raised_by,
    reading,
    routing,
    triggers,
)
from app.notices import schemas as s
from app.notices import workflow as case_tracker
from app.notices.access import ADMIN, CREATE, READ, UPDATE
from app.notices.case_status import COURT_STALE_STATES
from app.notices.court.models import CourtCase, CourtCaseChange, CourtCaseOrder
from app.notices.models import (
    Notice,
    NoticeCategory,
    NoticeDeadline,
    NoticeDocument,
    NoticeEvent,
    NoticeHearing,
    NoticeRoutingRule,
)
from app.notices.registration import IncomingFile, register_notice
from app.parties.models import LegalEntity
from app.search.fts import fts_usable, like_contains

logger = logging.getLogger(__name__)

CLOSED_MSG = "This notice is closed."
INTAKE_TYPE = "Legal Question — General"
OPEN_TABS = ("open", "needs_review", "confirm_match")
# Every state except these still gets deadline reminders and counts as live work.
LIVE = ("draft", "open", "acknowledged", "escalated")
EXCERPT_CHARS = 8000


def _names(db: Session, model, ids: set[str], attr: str = "name") -> dict[str, s.NamedRef]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {r.id: s.NamedRef(id=r.id, name=getattr(r, attr)) for r in db.scalars(
        select(model).where(model.id.in_(ids)))}


def _court_reference(notice: Notice, case) -> dict:
    """The notice's own court reference (what a paper notice printed), each blank filled from the linked court
    record. A court-found case has no paper, so without this the summary showed "—" for a court and case number
    the record holds."""
    own = {"court_name": notice.court_name, "court_level": notice.court_level, "case_number": notice.case_number,
           "case_type": notice.case_type, "case_year": notice.case_year, "printed_cnr": notice.printed_cnr}
    if case is None:
        return own
    level_name = {"SC": "Supreme Court", "HC": "High Court", "DC": "District Court", "TRIBUNAL": "Tribunal"}
    court = {"court_name": case.court_name or level_name.get(case.court_level or ""), "court_level": case.court_level, "case_number": case.case_number,
             "case_type": case.case_type, "case_year": case.filing_year,
             "printed_cnr": case.provider_case_id if case.is_official_cnr else None}
    return {k: own[k] if own[k] not in (None, "") else court[k] for k in own}


def _parties(raw) -> list[dict]:
    """Stored parties are {name, role}; the reader stores bare names (role unknown)."""
    out = []
    for p in raw or []:
        if isinstance(p, str) and p.strip():
            out.append({"name": p, "role": "other"})
        elif isinstance(p, dict) and p.get("name"):
            out.append({"name": p["name"], "role": p.get("role") or "other"})
    return out


def _page_finder(docs: list[NoticeDocument]):
    """text -> page number of its first appearance in a document that has a page_map, else None.
    Whitespace-insensitive, since the reader copies wording across line breaks."""
    haystacks = []
    for d in docs:
        if d.page_map and d.extracted_text:
            norm, idx = [], []
            for i, ch in enumerate(d.extracted_text):
                if not ch.isspace():
                    norm.append(ch.lower())
                    idx.append(i)
            haystacks.append(("".join(norm), idx, d.page_map))

    def find(value) -> int | None:
        needle = "".join(str(value).split()).lower() if value not in (None, "") else ""
        if not needle:
            return None
        for norm, idx, pages in haystacks:
            at = norm.find(needle)
            if at < 0:
                continue
            offset = idx[at]
            for number, span in pages.items():
                if span["start"] <= offset < span["end"]:
                    return int(number)
        return None

    return find


def _reading_view(notice: Notice, docs: list[NoticeDocument] | None = None) -> dict | None:
    r = notice.reading
    if not r:
        return None
    page = _page_finder(docs or [])
    blank = {"value": None, "confidence": "low"}
    failed = r.get("status") == "failed"
    out: dict = {
        "status": "failed" if failed else r.get("status") or "done",
        "failure_reason": (r.get("failure") or {}).get("reason") if failed else None,
        "prompt_version": r.get("prompt_version"), "read_at": r.get("read_at"),
    }
    for key in ("category_key", "addressed_to", "counterparty_name", "court_name", "court_level",
                "case_number", "case_type", "case_year", "printed_cnr", "notice_date",
                "received_or_served_date", "summary", "urgency"):
        field = r.get(key) or blank
        out[key] = {**field, "page": page(field.get("value"))}
    parties = r.get("parties") or blank
    names = [p["name"] for p in _parties(parties.get("value"))]
    out["parties"] = {"value": _parties(parties.get("value")) or None,
                      "confidence": parties.get("confidence", "low"),
                      "page": page(names[0]) if names else None}
    deadline = r.get("deadline") or {"facts": None, "confidence": "low"}
    out["deadline"] = {**deadline, "page": page((deadline.get("facts") or {}).get("quote"))}
    return out


@dataclass
class _Lookup:
    """Everything a page of rows needs, fetched once per page instead of once per row."""

    entities: dict
    categories: dict
    users: dict
    teams: dict
    cases: dict
    next_dl: dict
    dup_refs: dict


class NoticesService:
    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------ serialization

    def _lookup(self, notices: list[Notice]) -> _Lookup:
        db = self.db
        col = lambda attr: {getattr(n, attr) for n in notices if getattr(n, attr)}
        from app.notices.court.models import CourtCase

        ids = [n.id for n in notices]
        next_dl: dict[str, NoticeDeadline] = {}
        if ids:
            for d in db.scalars(select(NoticeDeadline).where(
                NoticeDeadline.notice_id.in_(ids), NoticeDeadline.superseded_at.is_(None),
                NoticeDeadline.cancelled_at.is_(None)).order_by(NoticeDeadline.due_date)):
                next_dl.setdefault(d.notice_id, d)
        case_ids = col("court_case_id")
        dup_ids = col("possible_duplicate_of_id")
        return _Lookup(
            entities=_names(db, LegalEntity, col("legal_entity_id")),
            categories={c.id: c for c in db.scalars(select(NoticeCategory).where(
                NoticeCategory.id.in_(col("category_id") or {""})))},
            users=_names(db, User, col("owner_user_id") | col("acknowledged_by_user_id")
                         | col("responded_by_user_id") | col("closed_by_user_id")
                         | col("reviewed_by_user_id"), "full_name"),
            teams=_names(db, IntakeTeam, col("team_id")),
            cases={c.id: c for c in db.scalars(select(CourtCase).where(
                CourtCase.id.in_(case_ids or {""})))},
            next_dl=next_dl,
            dup_refs={n.id: n.ref for n in db.scalars(select(Notice).where(
                Notice.id.in_(dup_ids or {""})))},
        )

    def _row(self, n: Notice, lk: _Lookup, today: date, now: datetime) -> dict:
        cat = lk.categories.get(n.category_id)
        dl = lk.next_dl.get(n.id)
        case = lk.cases.get(n.court_case_id)
        waiting = None
        if n.owner_user_id and n.acknowledged_at is None and n.status in LIVE:
            waiting = max(int((now - (n.routed_at or n.created_at)).total_seconds() // 60), 0)
        return {
            "id": n.id, "ref": n.ref, "direction": n.direction, "status": n.status,
            "closure_reason": n.closure_reason, "subject": n.subject,
            "legal_entity": lk.entities.get(n.legal_entity_id),
            "category": {"id": cat.id, "key": cat.key, "name": cat.name, "active": cat.active} if cat else None,
            "owner": lk.users.get(n.owner_user_id), "team": lk.teams.get(n.team_id),
            "priority": n.priority, "counterparty_name": n.counterparty_name,
            "received_on": n.received_on, "created_at": n.created_at,
            "next_deadline": None if dl is None else {
                "id": dl.id, "kind": dl.kind, "due_date": dl.due_date, "source_label": dl.source_label,
                "needs_confirmation": dl.needs_confirmation, "days_to_due": (dl.due_date - today).days},
            "court": None if case is None else {
                "court_case_id": case.id, "provider_case_id": case.provider_case_id,
                "court_level": case.court_level, "status": case.status, "sync_state": case.sync_state,
                "next_hearing_date": case.next_hearing_date, "last_success_at": case.last_success_at,
                "court_name": case.court_name, "case_number": case.case_number,
                "case_type": case.case_type},
            "court_match_state": n.court_match_state,
            "acknowledged": n.acknowledged_at is not None, "acknowledged_at": n.acknowledged_at,
            "waiting_minutes": waiting, "review_state": n.review_state,
            "failed_checks": list(n.failed_checks or []),
            "raised_by": n.raised_by, "raised_by_source": n.raised_by_source,
            "raised_by_reason": n.raised_by_reason,
            "possible_duplicate_of": ({"id": n.possible_duplicate_of_id, "ref": lk.dup_refs[n.possible_duplicate_of_id]}
                                      if n.possible_duplicate_of_id in lk.dup_refs else None),
        }

    def serialize_rows(self, notices: list[Notice]) -> list[s.NoticeRow]:
        lk, today, now = self._lookup(notices), utcnow().date(), utcnow()
        return [s.NoticeRow.model_validate(self._row(n, lk, today, now)) for n in notices]

    def serialize_row(self, notice: Notice) -> s.NoticeRow:
        return self.serialize_rows([notice])[0]

    def allowed_actions(self, perms: set[str], user: User, notice: Notice, *, has_documents: bool,
                        unconfirmed: bool, to_review: int = 0, outcomes_due: int = 0) -> list[str]:
        """What the page may enable for this viewer in this state (the UI never decides)."""
        closed = notice.status == "closed"
        act = access.can_act(perms, user, notice) and not closed
        upd = UPDATE in perms and not closed
        out = []

        def add(name: str, ok: bool) -> None:
            if ok:
                out.append(name)

        add("edit", act)
        add("attach_document", CREATE in perms and not closed)
        add("review", upd and notice.review_state in ("needs_review", "passed", "reviewed"))
        add("read_again", upd and has_documents and notice.review_state != "reading")
        add("acknowledge", act and notice.owner_user_id is not None and notice.acknowledged_at is None)
        add("reassign", act)
        add("draft_reply", act)
        add("record_response", act and notice.status != "draft")
        add("escalate", act and notice.status != "draft" and notice.intake_request_id is None)
        add("not_ours", act)
        add("move_to_intake", act)
        add("close", act)
        add("mark_sent", act and notice.direction == "sent" and notice.status == "draft")
        add("add_deadline", act)
        add("confirm_deadline", act and unconfirmed)
        add("clear_duplicate", UPDATE in perms and notice.possible_duplicate_of_id is not None)
        add("link_case", upd)
        add("refresh_court", notice.court_case_id is not None and not closed)
        add("enter_court_facts", act)
        add("review_updates", to_review > 0 and access.can_act(perms, user, notice))
        add("record_outcome", outcomes_due > 0 and act)
        add("add_hearing", act)
        add("record_settlement_offer", act)
        add("legal_hold", ADMIN in perms)
        add("delete", ADMIN in perms)
        return out

    def serialize_detail(self, user: User, notice: Notice) -> s.NoticeDetail:
        db, now = self.db, utcnow()
        today = now.date()
        lk = self._lookup([notice])
        row = self._row(notice, lk, today, now)
        docs = list(db.scalars(select(NoticeDocument).where(
            NoticeDocument.notice_id == notice.id, NoticeDocument.org_id == notice.org_id
        ).order_by(NoticeDocument.created_at, NoticeDocument.id)))
        dls = list(db.scalars(select(NoticeDeadline).where(
            NoticeDeadline.notice_id == notice.id).order_by(NoticeDeadline.due_date, NoticeDeadline.created_at)))
        events = list(db.scalars(select(NoticeEvent).where(
            NoticeEvent.notice_id == notice.id).order_by(NoticeEvent.created_at.desc(), NoticeEvent.id)))
        people = _names(db, User, {d.confirmed_by_user_id for d in dls} | {d.entered_by_user_id for d in dls}
                        | {e.actor_user_id for e in events}, "full_name")
        people.update(lk.users)
        rule = db.get(NoticeRoutingRule, notice.routing_rule_id) if notice.routing_rule_id else None
        intake = db.get(IntakeRequest, notice.intake_request_id) if notice.intake_request_id else None
        perms = access.viewer_permissions(db, user)
        live = [d for d in dls if d.superseded_at is None and d.cancelled_at is None]
        checks_view = [] if notice.review_state in ("not_applicable", "reading") else checks.evaluate_checks(db, notice)

        def state(d: NoticeDeadline) -> str:
            return "superseded" if d.superseded_at else "cancelled" if d.cancelled_at else "active"

        case_facts = self._case_facts(user, notice, perms, lk.cases.get(notice.court_case_id))
        allowed = self.allowed_actions(
            perms, user, notice, has_documents=bool(docs), unconfirmed=any(d.needs_confirmation for d in live),
            to_review=case_facts["to_review"], outcomes_due=case_facts["outcomes_due"])
        row.update(case_facts)
        row.update({
            "source": notice.source, "received_via": notice.received_via, "served_on": notice.served_on,
            "notice_date": notice.notice_date, "summary": notice.summary,
            "parties": _parties(notice.parties),
            "court_reference": _court_reference(notice, lk.cases.get(notice.court_case_id)),
            "court_match_method": notice.court_match_method, "deadline_facts": notice.deadline_facts,
            "reading": _reading_view(notice, docs),
            "workflow": case_tracker.view(db, user, notice, perms=perms, allowed=set(allowed)),
            "runs": triggers.runs_for(db, user, notice, perms),
            "legal_requests": db.scalar(select(func.count()).select_from(IntakeRequest).where(
                IntakeRequest.notice_id == notice.id, IntakeRequest.org_id == notice.org_id)) or 0,
            "review": {"state": notice.review_state, "checks": checks_view, "reason": notice.review_reason,
                       "reviewed_by": people.get(notice.reviewed_by_user_id), "reviewed_at": notice.reviewed_at},
            "documents": [{
                "id": d.id, "filename": d.filename, "mime_type": d.mime_type, "size_bytes": d.size_bytes,
                "sha256": d.sha256, "role": d.role, "text_status": d.text_status,
                "extraction_method": d.extraction_method, "extraction_quality": d.extraction_quality,
                "ocr_used": d.ocr_used, "created_at": d.created_at, "document_date": d.document_date,
                "document_date_source": d.document_date_source} for d in docs],
            "deadlines": [{
                "id": d.id, "kind": d.kind, "state": state(d), "title": d.title, "due_date": d.due_date,
                "source_kind": d.source_kind, "source_label": d.source_label, "source_quote": d.source_quote,
                "formula": d.formula, "needs_confirmation": d.needs_confirmation,
                "confirmed_by": people.get(d.confirmed_by_user_id), "confirmed_at": d.confirmed_at,
                "entered_by": people.get(d.entered_by_user_id), "court_case_id": d.court_case_id,
                "court_order_id": d.court_order_id, "superseded_by_id": d.superseded_by_id,
                "superseded_at": d.superseded_at, "cancelled_at": d.cancelled_at,
                "cancel_reason": d.cancel_reason, "last_reminder_stage": d.last_reminder_stage,
                "last_reminder_at": d.last_reminder_at, "days_to_due": (d.due_date - today).days,
                "created_at": d.created_at} for d in dls],
            "events": [{"id": e.id, "kind": e.kind, "body": e.body, "actor": people.get(e.actor_user_id),
                        "data": e.data, "created_at": e.created_at} for e in events],
            "ack": {"due_at": notice.ack_due_at, "limit_minutes": notice.ack_limit_minutes,
                    "acknowledged_at": notice.acknowledged_at,
                    "acknowledged_by": people.get(notice.acknowledged_by_user_id),
                    "channel": notice.acknowledged_channel, "reminded_at": notice.ack_reminded_at,
                    "escalated_at": notice.ack_escalated_at},
            "routing": {"rule": {"id": rule.id, "name": rule.name} if rule else None,
                        "routed_at": notice.routed_at, "via": notice.routed_via},
            "priority_set_by": notice.priority_set_by, "draft_reply": notice.draft_reply,
            "draft_reply_at": notice.draft_reply_at, "draft_reply_generated": notice.draft_reply_generated,
            "response_summary": notice.response_summary, "responded_on": notice.responded_on,
            "responded_by": people.get(notice.responded_by_user_id),
            "intake_request": {"id": intake.id, "ref": intake.ref} if intake else None,
            "closed_at": notice.closed_at, "closed_by": people.get(notice.closed_by_user_id),
            "closure_note": notice.closure_note, "legal_hold": bool(notice.legal_hold),
            "allowed_actions": allowed,
            "identification": self._identification(notice, people),
            "key_dates": self._key_dates(notice, lk.cases.get(notice.court_case_id), docs, live, people),
        })
        return s.NoticeDetail.model_validate(row)

    def _case_facts(self, user: User, notice: Notice, perms: set[str], case: CourtCase | None) -> dict:
        """Status, department, risk, counsel, next hearing and court updates of one case file (A5.10)."""
        db, today = self.db, case_status.local_today()
        st, stale = db.execute(
            select(case_status.status_expr(today), case_status.court_data_stale_expr())
            .select_from(Notice).outerjoin(CourtCase, CourtCase.id == Notice.court_case_id)
            .where(Notice.id == notice.id)).one()
        open_case = notice.status != "closed"
        due = db.scalar(select(func.count()).select_from(NoticeHearing).where(
            NoticeHearing.notice_id == notice.id, NoticeHearing.hearing_date < today,
            NoticeHearing.outcome.is_(None))) if open_case else 0
        nxt = db.scalar(select(NoticeHearing).where(
            NoticeHearing.notice_id == notice.id, NoticeHearing.hearing_date >= today,
            or_(NoticeHearing.outcome.is_(None), NoticeHearing.outcome != "moved"))
            .order_by(NoticeHearing.hearing_date).limit(1))
        contact = db.get(User, notice.business_contact_user_id) if notice.business_contact_user_id else None
        advocates = list(dict.fromkeys(
            a.strip() for a in ((case.advocates if case else None) or []) if isinstance(a, str) and a.strip()))
        updates, to_review = self._court_updates(user, notice, perms, case, today)
        return {
            "court_status": st, "court_data_stale": bool(stale), "department": notice.department,
            "department_source": notice.department_source, "risk": notice.risk, "our_counsel": notice.our_counsel,
            "counsel_suggestions": advocates,
            "business_contact": s.NamedRef(id=contact.id, name=contact.full_name) if contact else None,
            "next_hearing": hearings._out(nxt, today, {}, open_case) if nxt else None,
            "outcomes_due": due or 0, "court_updates": updates, "to_review": to_review,
        }

    def _court_updates(self, user: User, notice: Notice, perms: set[str], case: CourtCase | None,
                       today: date) -> tuple[list[s.CourtUpdate], int]:
        """The newest 50 changes (reviewed or not) plus what was already on file on day one."""
        if case is None:
            return [], 0
        db, can = self.db, access.can_act(perms, user, notice)
        title, aware = boards.case_title(notice, case), boards._aware
        kinds = CourtCaseChange.alert_kind.in_(boards.UPDATE_KINDS)
        to_review = db.scalar(select(func.count()).select_from(CourtCaseChange).where(
            CourtCaseChange.court_case_id == case.id, kinds, CourtCaseChange.reviewed_at.is_(None))) or 0
        changes = db.scalars(select(CourtCaseChange).where(CourtCaseChange.court_case_id == case.id, kinds)
                             .order_by(CourtCaseChange.fetched_at.desc()).limit(50)).all()
        by = _names(db, User, {c.reviewed_by_user_id for c in changes}, "full_name")
        out = [s.CourtUpdate(
            id=c.id, notice_id=notice.id, title=title, kind=c.alert_kind, field=c.field, old_value=c.old_value,
            new_value=c.new_value, at=aware(c.fetched_at), source="change",
            can_review=c.reviewed_at is None and can, reviewed_at=c.reviewed_at,
            reviewed_by=by.get(c.reviewed_by_user_id), review_note=c.review_note) for c in changes]
        since = today - timedelta(days=boards.RECENT_DAYS)
        for o in db.scalars(select(CourtCaseOrder).where(
                CourtCaseOrder.court_case_id == case.id, CourtCaseOrder.baseline.is_(True),
                CourtCaseOrder.order_date >= since, CourtCaseOrder.order_date <= today)):
            out.append(s.CourtUpdate(
                id=o.id, notice_id=notice.id, title=title, kind="order", field="order", old_value=None,
                new_value=o.description or o.provider_order_ref, at=aware(o.order_date), source="record",
                can_review=False, reviewed_at=None, reviewed_by=None, review_note=None))
        if case.decision_date and since <= case.decision_date <= today:
            out.append(s.CourtUpdate(
                id=f"{case.id}:decided:{notice.id}", notice_id=notice.id, title=title, kind="decided",
                field="decision_date", old_value=None, new_value=case.decision_date.isoformat(),
                at=aware(case.decision_date), source="record", can_review=False, reviewed_at=None,
                reviewed_by=None, review_note=None))
        out.sort(key=lambda u: u.at, reverse=True)
        return out[:50], to_review

    def _identification(self, notice: Notice, people: dict) -> dict | None:
        """The confirmed discovery candidate that opened this case file."""
        c = case_tracker._confirmed_candidate(self.db, notice)
        if c is None:
            return None
        by = c.decided_by or ("person" if c.decided_by_user_id else None)
        if by is None or c.decided_at is None:
            return None
        who = people.get(c.decided_by_user_id) or _names(
            self.db, User, {c.decided_by_user_id}, "full_name").get(c.decided_by_user_id)
        return {"candidate_id": c.id, "decided_by": by, "decided_by_user": who, "decided_at": c.decided_at,
                "score": float(c.score or 0), "matched_aliases": list(c.matched_aliases or []),
                "matched_party": c.matched_party, "our_role": c.our_role}

    def _key_dates(self, notice: Notice, case, docs: list, live: list, people: dict) -> list[dict]:
        """The seven named dates, each with its own source; nothing stands in for a missing one (A3.11)."""
        from app.notices.models import NoticeCourtFact as Fact

        no_case = "No court case linked"
        no_paper = notice.source == "discovery" and not any(d.role == "original" for d in docs)
        fact = self.db.scalars(select(Fact).where(
            Fact.notice_id == notice.id, Fact.org_id == notice.org_id, Fact.field == "next_hearing_date",
            Fact.replaced_at.is_(None))).first()
        out: list[dict] = []

        def add(key, label, value=None, source=None, note=None, at=None):
            out.append({"key": key, "label": label, "value": value, "at": at, "source": source,
                        "note": None if (value or at) else note})

        def from_case(key, label, value):
            note = no_case if case is None else "Not in the court record yet"
            add(key, label, value, "Court record" if value else None, note)

        hearing = case.next_hearing_date if case else None
        if hearing is None and fact is not None:
            try:
                typed = date.fromisoformat(str(fact.value)[:10])
            except ValueError:
                typed = None
            who = people.get(fact.entered_by_user_id) or _names(
                self.db, User, {fact.entered_by_user_id}, "full_name").get(fact.entered_by_user_id)
            add("next_hearing", "Next hearing", typed, f"Entered by {who.name if who else 'a person'}")
        else:
            from_case("next_hearing", "Next hearing", hearing)
        from_case("previous_hearing", "Previous hearing", case.last_hearing_date if case else None)
        from_case("case_filed", "Case filed", case.filing_date if case else None)

        r = notice.reading or {}

        def paper_date(value, reading_key, label_key, label):
            if value is None:
                add(label_key, label, None, None, "No paper notice yet" if no_paper else "Not on the notice")
                return
            stated = (r.get(reading_key) or {}).get("value")
            if stated and str(stated)[:10] == value.isoformat():
                source = "Paper notice"
            else:
                uid = notice.reviewed_by_user_id or notice.created_by_user_id
                who = people.get(uid) or _names(self.db, User, {uid}, "full_name").get(uid)
                source = f"Entered by {who.name if who else 'a person'}"
            add(label_key, label, value, source)

        paper_date(notice.notice_date, "notice_date", "notice_issued", "Notice issued")
        paper_date(notice.received_on, "received_or_served_date", "notice_received", "Notice received")
        reply = next((d for d in live if d.kind in ("notice", "order", "person")), None)
        add("reply_due", "Reply due", reply.due_date if reply else None, reply.source_label if reply else None,
            "No reply deadline counted")
        at = case.last_success_at if case else None
        add("court_retrieved", "Court record retrieved", None, "eCourtsIndia" if at else None,
            no_case if case is None else "Not retrieved yet", at=at)
        return out

    # ------------------------------------------------------------------- reads

    def _search(self, q: str):
        from app.notices.court.models import CourtCase

        pat = like_contains(q.strip())
        conds = [Notice.ref.ilike(pat, escape="\\"), Notice.subject.ilike(pat, escape="\\"),
                 Notice.counterparty_name.ilike(pat, escape="\\"), Notice.case_number.ilike(pat, escape="\\"),
                 Notice.printed_cnr.ilike(pat, escape="\\"),
                 Notice.court_case_id.in_(select(CourtCase.id).where(
                     CourtCase.provider_case_id.ilike(pat, escape="\\")))]
        if fts_usable(self.db, q):
            vec = func.to_tsvector("english", func.left(func.coalesce(NoticeDocument.extracted_text, ""), 200000))
            conds.append(exists().where(NoticeDocument.notice_id == Notice.id,
                                        vec.op("@@")(func.websearch_to_tsquery("english", q))))
        return or_(*conds)

    def _filters(self, user: User, p: s.NoticeListParams) -> list:
        from app.notices.court.models import CourtCase

        vis = access.visible_filter(self.db, user)
        f = [vis]
        if p.tab in ("needs_review", "confirm_match", "to_check"):
            access.require_queue_access(self.db, user)
        if p.tab == "closed":
            f.append(Notice.status == "closed")
        elif p.tab != "all":
            f.append(Notice.status != "closed")
            if p.tab == "needs_review":
                f.append(Notice.review_state == "needs_review")
            elif p.tab == "confirm_match":
                f.append(Notice.court_match_state == "needs_confirmation")
            elif p.tab == "to_check":
                f.append(or_(Notice.review_state == "needs_review",
                             Notice.court_match_state == "needs_confirmation"))
            elif p.tab == "mine":
                f.append(Notice.owner_user_id == user.id)
        for col, val in (("legal_entity_id", p.legal_entity_id), ("category_id", p.category_id),
                         ("team_id", p.team_id), ("owner_user_id", p.owner_user_id), ("status", p.status),
                         ("priority", p.priority), ("direction", p.direction), ("court_level", p.court_level),
                         ("raised_by", p.raised_by)):
            if val is not None:
                f.append(getattr(Notice, col) == val)
        if p.q and p.q.strip():
            f.append(self._search(p.q))
        if p.court:
            pat = like_contains(p.court.strip())
            f.append(or_(Notice.court_name.ilike(pat, escape="\\"), Notice.court_case_id.in_(
                select(CourtCase.id).where(CourtCase.court_name.ilike(pat, escape="\\")))))
        if p.case_number:
            pat = like_contains(p.case_number.strip())
            f.append(or_(Notice.case_number.ilike(pat, escape="\\"), Notice.printed_cnr.ilike(pat, escape="\\"),
                         Notice.court_case_id.in_(select(CourtCase.id).where(
                             CourtCase.provider_case_id.ilike(pat, escape="\\")))))
        if p.received_from:
            f.append(Notice.received_on >= p.received_from)
        if p.received_to:
            f.append(Notice.received_on <= p.received_to)
        if p.deadline_from or p.deadline_to:
            dl = [NoticeDeadline.notice_id == Notice.id, NoticeDeadline.superseded_at.is_(None),
                  NoticeDeadline.cancelled_at.is_(None)]
            if p.deadline_from:
                dl.append(NoticeDeadline.due_date >= p.deadline_from)
            if p.deadline_to:
                dl.append(NoticeDeadline.due_date <= p.deadline_to)
            f.append(exists().where(*dl))
        if p.unacknowledged:
            f.append(and_(Notice.owner_user_id.is_not(None), Notice.acknowledged_at.is_(None),
                          Notice.status.not_in(("responded", "closed"))))
        if p.unassigned:
            f.append(Notice.owner_user_id.is_(None))
        if p.court_stale:
            f.append(Notice.court_case_id.in_(select(CourtCase.id).where(
                CourtCase.org_id == user.org_id, CourtCase.sync_state.in_(COURT_STALE_STATES))))
        return f

    @staticmethod
    def _order(sort: str) -> list:
        newest = [Notice.created_at.desc(), Notice.id]
        if sort == "deadline":
            nxt = select(func.min(NoticeDeadline.due_date)).where(
                NoticeDeadline.notice_id == Notice.id, NoticeDeadline.superseded_at.is_(None),
                NoticeDeadline.cancelled_at.is_(None)).scalar_subquery()
            return [nxt.asc().nulls_last(), *newest]
        if sort == "priority":
            rank = case({"Critical": 0, "High": 1, "Medium": 2, "Low": 3}, value=Notice.priority, else_=4)
            return [rank, *newest]
        return newest

    def list_notices(self, user: User, params: s.NoticeListParams) -> s.NoticeListResponse:
        f = self._filters(user, params)
        total = self.db.scalar(select(func.count()).select_from(Notice).where(*f)) or 0
        rows = list(self.db.scalars(select(Notice).where(*f).order_by(*self._order(params.sort))
                                    .offset((params.page - 1) * params.page_size).limit(params.page_size)))
        return s.NoticeListResponse(items=self.serialize_rows(rows), total=total, page=params.page,
                                    page_size=params.page_size)

    def summary(self, user: User) -> s.NoticeSummary:
        from app.notices.court.models import CourtCase, CourtCaseCandidate

        db = self.db
        vis = access.visible_filter(db, user)
        perms = access.viewer_permissions(db, user)
        today = case_status.local_today()

        def count(*conds) -> int:
            return db.scalar(select(func.count()).select_from(Notice).where(vis, *conds)) or 0

        def with_deadline(*conds) -> int:
            return count(Notice.status.not_in(deadlines.NOT_REMINDED), exists().where(
                NoticeDeadline.notice_id == Notice.id, NoticeDeadline.superseded_at.is_(None),
                NoticeDeadline.cancelled_at.is_(None), *conds))

        queues = READ in perms
        possible = db.scalar(select(func.count()).select_from(CourtCaseCandidate).where(
            CourtCaseCandidate.org_id == user.org_id, CourtCaseCandidate.purpose == "discovery",
            CourtCaseCandidate.status == "pending")) if queues else None
        # Distinct cases: two notices on one case are one warning, not two.
        court_stale = db.scalar(
            select(func.count(func.distinct(CourtCase.id)))
            .join(Notice, Notice.court_case_id == CourtCase.id)
            .where(vis, Notice.status != "closed", CourtCase.org_id == user.org_id,
                   CourtCase.sync_state.in_(COURT_STALE_STATES))) or 0
        month_end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
        hearings = sorted(case_status.upcoming_hearings(db, vis, today), key=lambda h: (h.on, h.ref))
        nxt = hearings[0] if hearings else None
        nxt_court = nxt.court_name if nxt else None
        return s.NoticeSummary(
            viewer=s.NoticeViewer(**access.viewer(db, user)),
            tabs=s.NoticeSummaryTabs(
                open=count(Notice.status != "closed"),
                needs_review=count(Notice.status != "closed", Notice.review_state == "needs_review") if queues else None,
                confirm_match=count(Notice.status != "closed", Notice.court_match_state == "needs_confirmation")
                if queues else None,
                possible_cases=possible, closed=count(Notice.status == "closed"),
                mine=count(Notice.status != "closed", Notice.owner_user_id == user.id),
                to_check=count(Notice.status != "closed", or_(
                    Notice.review_state == "needs_review", Notice.court_match_state == "needs_confirmation"))
                if queues else None,
                review=(count(Notice.status != "closed", Notice.court_match_state == "needs_confirmation")
                        + (db.scalar(select(func.count()).select_from(CourtCaseCandidate).where(
                            CourtCaseCandidate.org_id == user.org_id, CourtCaseCandidate.purpose == "discovery",
                            CourtCaseCandidate.status == "pending",
                            CourtCaseCandidate.identification == "needs_review")) or 0))
                if queues else None),
            overdue=with_deadline(NoticeDeadline.due_date < today),
            due_this_week=with_deadline(NoticeDeadline.due_date >= today,
                                        NoticeDeadline.due_date <= today + timedelta(days=7)),
            unacknowledged=count(Notice.owner_user_id.is_not(None), Notice.acknowledged_at.is_(None),
                                 Notice.status.not_in(("responded", "closed"))),
            unconfirmed_deadlines=with_deadline(NoticeDeadline.needs_confirmation.is_(True)),
            court_stale=court_stale,
            unassigned=count(Notice.status != "closed", Notice.owner_user_id.is_(None)),
            open_raised=s.RaisedCounts(us=count(Notice.status != "closed", Notice.raised_by == "us"),
                                       them=count(Notice.status != "closed", Notice.raised_by == "them")),
            hearings_this_month=sum(1 for h in hearings if h.on <= month_end),
            next_hearing=None if nxt is None else s.NoticeNextHearing(
                hearing_on=nxt.on, notice_id=nxt.notice_id, ref=nxt.ref, court_name=nxt_court),
        )

    def get_detail(self, user: User, notice_id: str) -> s.NoticeDetail:
        try:
            notice = access.get_visible_notice(self.db, user, notice_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            # A paper notice merged into its case's case file answers with the case file.
            into = self.db.scalar(select(Notice.merged_into_id).where(
                Notice.id == notice_id, Notice.org_id == user.org_id, Notice.merged_into_id.is_not(None)))
            if into is None:
                raise
            notice = access.get_visible_notice(self.db, user, into)
        return self.serialize_detail(user, notice)

    def set_document_date(self, user: User, notice_id: str, document_id: str,
                          payload: s.DocumentPatch) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        doc = self.db.scalars(select(NoticeDocument).where(
            NoticeDocument.id == document_id, NoticeDocument.notice_id == notice.id,
            NoticeDocument.org_id == notice.org_id)).first()
        if doc is None:
            raise HTTPException(404, "Document not found")
        before = {"document_date": _jsonable(doc.document_date), "source": doc.document_date_source}
        doc.document_date = payload.document_date
        doc.document_date_source = "person" if payload.document_date else None
        after = {"document_date": _jsonable(doc.document_date), "source": doc.document_date_source}
        history.record(self.db, notice, action="notice.document_date_set", kind="document_date_set",
                       actor_user_id=user.id, body=f"Date of {doc.filename} set", before=before, after=after,
                       data={"document_id": doc.id})
        return self._done(user, notice)

    def assignees(self, user: User) -> s.NoticeAssignees:
        db = self.db
        teams = list(db.scalars(select(IntakeTeam).where(
            IntakeTeam.org_id == user.org_id, IntakeTeam.active.is_(True)).order_by(IntakeTeam.name)))
        by_team = {t.id: s.NamedRef(id=t.id, name=t.name) for t in teams}
        members: dict[str, list[s.NamedRef]] = {}
        for m in db.scalars(select(IntakeTeamMember).where(
                IntakeTeamMember.org_id == user.org_id, IntakeTeamMember.active.is_(True))):
            if m.team_id in by_team:
                members.setdefault(m.user_id, []).append(by_team[m.team_id])
        users = db.scalars(select(User).where(
            User.org_id == user.org_id, User.status == UserStatus.ACTIVE).order_by(User.full_name))
        return s.NoticeAssignees(
            users=[s.NoticeAssigneeUser(id=u.id, name=u.full_name, teams=members.get(u.id, [])) for u in users],
            teams=list(by_team.values()))

    def deadline_preview(self, payload: s.DeadlinePreviewRequest) -> s.DeadlinePreview:
        r = deadlines.count_deadline(
            payload.deadline_facts.model_dump(mode="json"),
            {"notice_date": payload.notice_date, "receipt": payload.received_on,
             "service": payload.served_on, "order_date": None})
        return s.DeadlinePreview(due=r["due"], formula=r["formula"], reason=r["reason"],
                                 needs_person=r["needs_person"])

    # ----------------------------------------------------------------- helpers

    def _acting(self, user: User, notice_id: str) -> Notice:
        """Visible (404), lockable row the caller may act on (403)."""
        notice = access.get_visible_notice(self.db, user, notice_id, for_update=True)
        access.require_act(self.db, user, notice)
        return notice

    @staticmethod
    def _open_only(notice: Notice) -> None:
        if notice.status == "closed":
            raise HTTPException(409, CLOSED_MSG)

    def _done(self, user: User, notice: Notice) -> s.NoticeDetail:
        notice.updated_by_user_id = user.id
        self.db.commit()
        self.db.refresh(notice)
        return self.serialize_detail(user, notice)

    # ----------------------------------------------------------------- actions

    def complete_step(self, user: User, notice_id: str, step_id: str,
                      payload: s.StepCompleteRequest) -> s.NoticeDetail:
        """Row 71: who may act is decided by the step, so only visibility is checked here."""
        notice = access.get_visible_notice(self.db, user, notice_id, for_update=True)
        case_tracker.complete(self.db, user, notice, step_id, payload)
        return self._done(user, notice)

    def settlement_offer(self, user: User, notice_id: str, payload: s.SettlementOfferRequest) -> s.NoticeDetail:
        """The owner (or the legal team) records an offer: the event is on the timeline, and the settlement-offer
        notice workflow starts if one matches (A5.13)."""
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        note = (payload.note or "").strip() or None
        day = payload.received_on.isoformat()
        event = history.record(
            self.db, notice, action="notice.settlement_offer_recorded", kind="settlement_offer_recorded",
            actor_user_id=user.id, body=f"Settlement offer of {day}" + (f": {note}" if note else ""),
            data={"received_on": day, "note": note})
        self.db.flush()
        triggers.fire(self.db, notice, "settlement_offer", ref=event.id, anchor=payload.received_on,
                      actor_user_id=user.id)
        return self._done(user, notice)

    def patch(self, user: User, notice_id: str, payload: s.NoticePatch) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        before, after = {}, {}
        anchors = False
        sent = payload.model_fields_set
        dept = payload.department.strip() if payload.department else None
        if "department" in sent and dept and dept not in departments.department_options():
            raise HTTPException(422, "That department is not in the list.")
        if payload.business_contact_user_id and self.db.scalar(select(User.id).where(
                User.id == payload.business_contact_user_id, User.org_id == user.org_id)) is None:
            raise HTTPException(422, "That person is not a user in this organisation.")
        if "raised_by" in sent:
            raised_by.set_by_person(self.db, notice, payload.raised_by, actor_user_id=user.id)
        if "department" in sent and dept != notice.department:
            old = notice.department
            notice.department, notice.department_source = dept, ("user" if dept else None)
            history.record(self.db, notice, action="notice.department_set", kind="department_set",
                           actor_user_id=user.id, body=f"Department: {dept or 'cleared'}",
                           before={"department": old}, after={"department": dept})
        for name in sent - {"raised_by", "department"}:
            value = getattr(payload, name)
            if value is None and name in ("subject",):
                continue  # a notice keeps a subject
            if name == "our_counsel":
                value = (value or "").strip() or None
            old = getattr(notice, name)
            if old == value:
                continue
            before[name], after[name] = _jsonable(old), _jsonable(value)
            setattr(notice, name, value)
            anchors |= name in ("notice_date", "received_on", "served_on")
            if name == "priority":
                notice.priority_set_by = "person" if value else None
            if name == "draft_reply":
                notice.draft_reply_at, notice.draft_reply_generated = utcnow(), False
        if before:
            history.record(self.db, notice, action="notice.edited", kind="edited", actor_user_id=user.id,
                           body="Edited " + ", ".join(sorted(before)), before=before, after=after)
            case_tracker.attach(self.db, notice, actor_user_id=user.id)
        if anchors:
            deadlines.recount_after_anchor_change(self.db, notice, actor_user_id=user.id)
        return self._done(user, notice)

    # ---------------------------------------------------------- court updates

    def _mark_reviewed(self, user: User, notice: Notice, change_ids: list[str] | None, note: str | None) -> int:
        """Mark updates of this case reviewed; ones already reviewed stay as they were. No commit."""
        db = self.db
        q = select(CourtCaseChange).where(
            CourtCaseChange.court_case_id == notice.court_case_id, CourtCaseChange.org_id == notice.org_id,
            CourtCaseChange.alert_kind.in_(boards.UPDATE_KINDS))
        if notice.court_case_id is None:
            rows = []
        else:
            rows = db.scalars(q.with_for_update()).all()
        if change_ids is not None:
            known = {c.id for c in rows}
            if any(i not in known for i in change_ids):
                raise HTTPException(404, "Court update not found")
            rows = [c for c in rows if c.id in set(change_ids)]
        rows = [c for c in rows if c.reviewed_at is None]
        now, note = utcnow(), (note or "").strip() or None
        for c in rows:
            c.reviewed_at, c.reviewed_by_user_id, c.review_note = now, user.id, note
        if rows:
            history.record(db, notice, action="notice.court_updates_reviewed", kind="court_updates_reviewed",
                           actor_user_id=user.id, body=f"Reviewed {len(rows)} court update(s)",
                           data={"change_ids": [c.id for c in rows], "note": note})
        return len(rows)

    def review_updates(self, user: User, notice_id: str, payload: s.ReviewUpdatesRequest) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        self._mark_reviewed(user, notice, payload.change_ids, payload.note)
        return self._done(user, notice)

    # ------------------------------------------------------------------- bulk

    def bulk(self, user: User, payload: s.BulkRequest) -> s.BulkResult:
        """Each id runs the one-at-a-time method, which commits (or fails) on its own, so one refusal
        never undoes the others. ponytail: each id also builds its detail; a lighter return if 100 is slow."""
        a = payload.action
        need = {"set_department": payload.department, "set_risk": payload.risk, "reassign": payload.owner_user_id}
        if a in need and not need[a]:
            raise HTTPException(422, f"{a} needs {'owner_user_id' if a == 'reassign' else a.removeprefix('set_')}.")
        if a == "set_department" and payload.department not in departments.department_options():
            raise HTTPException(422, "That department is not in the list.")
        done, failed = [], []
        for nid in dict.fromkeys(payload.notice_ids):
            try:
                if a == "set_department":
                    self.patch(user, nid, s.NoticePatch(department=payload.department))
                elif a == "set_risk":
                    self.patch(user, nid, s.NoticePatch(risk=payload.risk))
                elif a == "reassign":
                    self.reassign(user, nid, s.ReassignRequest(
                        owner_user_id=payload.owner_user_id, team_id=payload.team_id, reason=payload.note))
                else:
                    self.review_updates(user, nid, s.ReviewUpdatesRequest(note=payload.note))
                done.append(nid)
            except HTTPException as exc:
                self.db.rollback()
                failed.append(s.BulkFailure(
                    notice_id=nid, reason="not found" if exc.status_code == 404 else str(exc.detail)))
        return s.BulkResult(done=done, failed=failed)

    def acknowledge(self, user: User, notice_id: str, *, channel: str = "web") -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        if notice.owner_user_id is None:
            raise HTTPException(409, "This notice has no owner yet.")
        if notice.acknowledged_at is not None:
            raise HTTPException(409, "This notice is already acknowledged.")
        now = utcnow()
        notice.acknowledged_at, notice.acknowledged_by_user_id = now, user.id
        notice.acknowledged_channel = channel if channel in ("web", "api") else "web"
        if notice.status == "open":  # a draft stays a draft until it is sent
            notice.status = "acknowledged"
        history.record(self.db, notice, action="notice.acknowledged", kind="acknowledged",
                       actor_user_id=user.id, body="Acknowledged",
                       data={"user_id": user.id, "at": now.isoformat(), "channel": notice.acknowledged_channel})
        return self._done(user, notice)

    def reassign(self, user: User, notice_id: str, payload: s.ReassignRequest) -> s.NoticeDetail:
        db = self.db
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        target = db.scalars(select(User).where(User.id == payload.owner_user_id,
                                               User.org_id == user.org_id)).first()
        if target is None:
            raise HTTPException(404, "User not found")
        if target.status != UserStatus.ACTIVE:
            raise HTTPException(422, "That person is not an active user.")
        if target.id == notice.owner_user_id:
            raise HTTPException(422, "That person already owns this notice.")
        team_id = notice.team_id
        if "team_id" in payload.model_fields_set:
            team_id = payload.team_id
            if team_id and db.scalars(select(IntakeTeam.id).where(
                    IntakeTeam.id == team_id, IntakeTeam.org_id == user.org_id)).first() is None:
                raise HTTPException(404, "Team not found")
        routing.assign_owner(db, notice, owner_user_id=target.id, team_id=team_id, via="manual",
                             actor_user_id=user.id, reason=payload.reason)
        if notice.status == "acknowledged":  # the new owner has not acknowledged anything yet
            notice.status = "open"
        return self._done(user, notice)

    def _document_text(self, notice: Notice) -> str:
        """Text of the files, longest first: the full copy beats a covering note."""
        texts = sorted((d or "" for d in self.db.scalars(select(NoticeDocument.extracted_text).where(
            NoticeDocument.notice_id == notice.id))), key=len, reverse=True)
        return "\n\n".join(t for t in texts if t.strip())

    def draft_reply(self, user: User, notice_id: str) -> s.NoticeDetail:
        from app.notices.drafting import draft_notice_response

        db = self.db
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        nxt = deadlines.next_deadline(notice)
        cat = db.get(NoticeCategory, notice.category_id) if notice.category_id else None
        text = self._document_text(notice)
        db.commit()  # no row or audit lock may be held across the slow AI call
        result = draft_notice_response(db, org_id=user.org_id, notice=notice, document_text=text,
                                       category_name=cat.name if cat else None,
                                       response_due=nxt.due_date if nxt else None)
        notice = self._acting(user, notice_id)
        self._open_only(notice)  # it may have been closed while the model worked
        notice.draft_reply, notice.draft_reply_at = result["draft"], utcnow()
        notice.draft_reply_generated = result["generated"]
        history.record(db, notice, action="notice.reply_drafted", kind="reply_drafted", actor_user_id=user.id,
                       body="Drafted a reply (not sent)" + ("" if result["generated"] else " from the template"),
                       data={"generated": result["generated"]})
        return self._done(user, notice)

    def record_response(self, user: User, notice_id: str, payload: s.ResponseRecord) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        if notice.status == "draft":
            raise HTTPException(409, "A draft notice has not been sent yet.")
        now = utcnow()
        notice.status, notice.response_summary = "responded", payload.summary.strip()
        notice.responded_on, notice.responded_at, notice.responded_by_user_id = payload.responded_on, now, user.id
        history.record(self.db, notice, action="notice.response_recorded", kind="response_recorded",
                       actor_user_id=user.id, body=f"Response recorded (sent {payload.responded_on})",
                       data={"responded_on": payload.responded_on.isoformat()})
        return self._done(user, notice)

    def _file_request(self, user: User, notice: Notice, *, description: str, priority: str,
                      attach: bool = False, type_label: str = INTAKE_TYPE, field_values: dict | None = None,
                      attachments=(), subject: str | None = None) -> dict:
        """File a Legal Intake request from the notice. `create_request` commits inside
        (the audit lock is released), so callers write their own audit rows afterwards."""
        from app.intake import service as intake_service
        from app.intake.schemas import RequestCreate

        db = self.db
        ticket = intake_service.create_request(db, actor=user, payload=RequestCreate(
            type_label=type_label, subject=subject or f"{notice.ref}: {notice.subject or 'Legal notice'}"[:200],
            description=description, priority=priority, source="api", field_values=field_values,
            attachments=list(attachments)))
        # every request filed from a notice points back at it (escalate, move-to-intake, Ask Legal)
        db.execute(update(IntakeRequest).where(IntakeRequest.id == ticket["id"]).values(notice_id=notice.id))
        db.commit()
        if attach:
            from app.intake.ingest import IngestService

            ingest = IngestService(db)
            for doc in db.scalars(select(NoticeDocument).where(NoticeDocument.notice_id == notice.id,
                                                              NoticeDocument.org_id == notice.org_id)):
                key = db.scalar(select(StorageObject.storage_key).where(StorageObject.id == doc.storage_object_id))
                try:
                    ingest._ingest_attachment(requester=user, request_id=ticket["id"], filename=doc.filename,
                                              mime_type=doc.mime_type, content=storage_service.read_bytes(key))
                except Exception:  # one unreadable file must not lose the request
                    logger.warning("Could not attach %s to %s", doc.id, ticket["ref"], exc_info=True)
        return ticket

    def escalate(self, user: User, notice_id: str, payload: s.EscalateRequest) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        if notice.status == "draft":
            raise HTTPException(409, "A draft notice has not been sent yet.")
        if notice.intake_request_id:
            raise HTTPException(409, "This notice is already linked to a request.")
        nxt = deadlines.next_deadline(notice)
        overdue = nxt is not None and nxt.due_date < utcnow().date()
        description = (
            f"Escalated from notice {notice.ref}.\n\nFrom: {notice.counterparty_name or 'unknown'}\n"
            f"{notice.summary or ''}\n\nReason for escalation: {payload.reason.strip()}"
            + (f"\nNext deadline: {nxt.due_date}" if nxt else "")).strip()
        ticket = self._file_request(user, notice, description=description,
                                    priority="Critical" if overdue else notice.priority or "High")
        notice = access.get_visible_notice(self.db, user, notice_id, for_update=True)
        notice.intake_request_id, notice.status = ticket["id"], "escalated"
        history.record(self.db, notice, action="notice.escalated", kind="escalated", actor_user_id=user.id,
                       body=f"Opened {ticket['ref']}: {payload.reason.strip()}",
                       data={"intake_request_id": ticket["id"], "intake_ref": ticket["ref"]})
        return self._done(user, notice)

    def _close(self, user: User, notice: Notice, *, reason: str, note: str | None, action: str, body: str) -> None:
        if notice.status == "closed":
            raise HTTPException(409, "This notice is already closed.")
        notice.status, notice.closure_reason = "closed", reason
        notice.closure_note = (note or "").strip() or None
        notice.closed_at = notice.closed_at or utcnow()  # stamped once, never overwritten (FR-040)
        notice.closed_by_user_id = user.id
        self._mark_reviewed(user, notice, None, "Closed with the case")
        triggers.cancel_open(self.db, notice, "The case was closed.")
        history.record(self.db, notice, action=action, kind=action.removeprefix("notice."), actor_user_id=user.id,
                       body=body, data={"closure_reason": reason, "note": notice.closure_note})

    def not_ours(self, user: User, notice_id: str, payload: s.ReasonRequest) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        reason = payload.reason.strip()
        if len(reason) < 3:
            raise HTTPException(422, "Say why this notice is not ours.")
        self._close(user, notice, reason="not_ours", note=reason, action="notice.not_ours",
                    body=f"Marked not ours: {reason}")
        return self._done(user, notice)

    def move_to_intake(self, user: User, notice_id: str, payload: s.NoteRequest) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        excerpt = self._document_text(notice)[:EXCERPT_CHARS]
        description = (f"Moved from notice {notice.ref}.\n\n{notice.summary or ''}\n"
                       + (f"\nNote: {payload.note.strip()}\n" if payload.note and payload.note.strip() else "")
                       + (f"\n--- Text of the notice ---\n{excerpt}" if excerpt else "")).strip()
        ticket = self._file_request(user, notice, description=description, priority=notice.priority or "Medium",
                                    attach=True)
        notice = access.get_visible_notice(self.db, user, notice_id, for_update=True)
        notice.intake_request_id = ticket["id"]
        self._close(user, notice, reason="moved_to_intake", note=payload.note, action="notice.moved_to_intake",
                    body=f"Moved to Legal Intake as {ticket['ref']}")
        return self._done(user, notice)

    def close(self, user: User, notice_id: str, payload: s.NoteRequest) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        self._close(user, notice, reason="closed", note=payload.note, action="notice.closed", body="Closed")
        return self._done(user, notice)

    def mark_sent(self, user: User, notice_id: str, payload: s.MarkSentRequest) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        if notice.direction != "sent" or notice.status != "draft":
            raise HTTPException(409, "Only an outgoing draft can be marked as sent.")
        notice.status = "open"
        history.record(self.db, notice, action="notice.marked_sent", kind="marked_sent", actor_user_id=user.id,
                       body=f"Marked as sent on {payload.sent_on}", data={"sent_on": payload.sent_on.isoformat()})
        return self._done(user, notice)

    def clear_duplicate(self, user: User, notice_id: str) -> s.NoticeDetail:
        notice = access.get_visible_notice(self.db, user, notice_id, for_update=True)
        if notice.possible_duplicate_of_id is None:
            raise HTTPException(409, "This notice is not flagged as a possible duplicate.")
        was = notice.possible_duplicate_of_id
        notice.possible_duplicate_of_id = None
        history.record(self.db, notice, action="notice.duplicate_cleared", kind="duplicate_cleared",
                       actor_user_id=user.id, body="Not a duplicate", data={"was_duplicate_of": was})
        return self._done(user, notice)

    def set_legal_hold(self, user: User, notice_id: str, payload: s.LegalHoldRequest) -> s.NoticeDetail:
        notice = access.get_visible_notice(self.db, user, notice_id, for_update=True)
        before = bool(notice.legal_hold)
        notice.legal_hold = payload.on
        history.record(self.db, notice, action="notice.legal_hold_changed", kind="legal_hold_changed",
                       actor_user_id=user.id, body="Legal hold " + ("placed" if payload.on else "lifted"),
                       before={"legal_hold": before}, after={"legal_hold": payload.on})
        return self._done(user, notice)

    def delete(self, user: User, notice_id: str) -> None:
        """Soft delete. Under legal hold the refusal is audited and that row is committed
        BEFORE the 409, or the rollback of the failed request would erase the evidence."""
        notice = access.get_visible_notice(self.db, user, notice_id, for_update=True)
        if notice.legal_hold:
            history.record(self.db, notice, action="notice.delete_refused", kind="delete_refused",
                           actor_user_id=user.id, body="Deletion refused: the notice is under legal hold")
            self.db.commit()
            raise HTTPException(409, "This notice is under legal hold and cannot be deleted.")
        notice.deleted_at, notice.deleted_by_user_id = utcnow(), user.id
        history.record(self.db, notice, action="notice.deleted", kind="deleted", actor_user_id=user.id,
                       body="Deleted")
        self.db.commit()

    # ------------------------------------------------------------- deadlines

    def add_deadline(self, user: User, notice_id: str, payload: s.DeadlineCreate) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        self._open_only(notice)
        deadlines.add_person_deadline(self.db, notice, due_date=payload.due_date, title=payload.title.strip(),
                                      actor_user_id=user.id)
        return self._done(user, notice)

    def confirm_deadline(self, user: User, notice_id: str, deadline_id: str) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        deadlines.confirm_deadline(self.db, notice, deadline_id, actor_user_id=user.id)
        return self._done(user, notice)

    def replace_deadline(self, user: User, notice_id: str, deadline_id: str,
                         payload: s.DeadlineReplace) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        deadlines.replace_deadline(self.db, notice, deadline_id, due_date=payload.due_date,
                                   note=payload.note.strip(), actor_user_id=user.id)
        return self._done(user, notice)

    def cancel_deadline(self, user: User, notice_id: str, deadline_id: str,
                        payload: s.ReasonRequest) -> s.NoticeDetail:
        notice = self._acting(user, notice_id)
        deadlines.cancel_deadline(self.db, notice, deadline_id, reason=payload.reason.strip(),
                                  actor_user_id=user.id)
        return self._done(user, notice)

    # ---------------------------------------------------------------- documents

    def document_content(self, user: User, notice_id: str, document_id: str, *,
                         download: bool = False) -> tuple[bytes, str, str]:
        """(bytes, mime type, filename). Every view or download is audited, committed
        before the bytes are returned."""
        db = self.db
        notice = access.get_visible_notice(db, user, notice_id)
        doc = db.scalars(select(NoticeDocument).where(NoticeDocument.id == document_id,
                                                      NoticeDocument.notice_id == notice.id,
                                                      NoticeDocument.org_id == notice.org_id)).first()
        obj = db.get(StorageObject, doc.storage_object_id) if doc else None
        if doc is None or obj is None:
            raise HTTPException(404, "Document not found")
        content = storage_service.read_bytes(obj.storage_key)
        verb = "downloaded" if download else "viewed"
        history.record(db, notice, action=f"notice.document.{verb}", kind=f"document_{verb}",
                       actor_user_id=user.id, body=f"{doc.filename} {verb}", data={"document_id": doc.id,
                                                                                      "sha256": doc.sha256})
        db.commit()
        return content, doc.mime_type, doc.filename

    def attach_document(self, user: User, notice_id: str, file: IncomingFile) -> s.NoticeDetail:
        """Add one already-validated file (route runs `ingest_upload`/`check_incoming_file`).
        Bytes stored then rows; any failure after the save deletes the bytes."""
        db = self.db
        notice = access.get_visible_notice(db, user, notice_id, for_update=True)
        self._open_only(notice)
        key = None
        try:
            stored = storage_service.save_bytes(org_id=notice.org_id, filename=file.filename,
                                                mime_type=file.mime_type, content=file.content)
            key = stored.storage_key
            obj = StorageObject(org_id=notice.org_id, storage_key=key, filename=stored.filename,
                                mime_type=stored.mime_type, size_bytes=stored.size_bytes,
                                sha256_hash=stored.sha256_hash, created_by_user_id=user.id,
                                updated_by_user_id=user.id)
            db.add(obj)
            db.flush()
            db.add(NoticeDocument(org_id=notice.org_id, notice_id=notice.id, storage_object_id=obj.id,
                                  filename=stored.filename, mime_type=stored.mime_type,
                                  size_bytes=stored.size_bytes, sha256=stored.sha256_hash, role="attachment",
                                  created_by_user_id=user.id, updated_by_user_id=user.id))
            history.record(db, notice, action="notice.document.added", kind="document_added",
                           actor_user_id=user.id, body=f"Added {stored.filename}",
                           data={"filename": stored.filename, "sha256": stored.sha256_hash})
            return self._done(user, notice)
        except Exception:
            db.rollback()
            if key:
                try:
                    storage_service.delete_bytes_permanently(key)
                except Exception:
                    logger.exception("Could not delete stored bytes %s after a failed attach", key)
            raise

    # ----------------------------------------------------------- review / read

    def review(self, user: User, notice_id: str, payload: s.NoticeReviewSubmit) -> s.NoticeDetail:
        db = self.db
        notice = access.get_visible_notice(db, user, notice_id, for_update=True)
        self._open_only(notice)
        if notice.review_state in ("reading", "matching"):
            raise HTTPException(409, "This notice is still being read or matched; try again shortly.")
        sent = payload.model_fields_set
        if "category_id" in sent and payload.category_id:
            cat = db.scalars(select(NoticeCategory).where(NoticeCategory.id == payload.category_id,
                                                          NoticeCategory.org_id == user.org_id)).first()
            if cat is None:
                raise HTTPException(404, "Category not found")
            if not cat.active:
                raise HTTPException(422, "That category is no longer in use.")
        if "legal_entity_id" in sent and payload.legal_entity_id and db.scalars(select(LegalEntity.id).where(
                LegalEntity.id == payload.legal_entity_id, LegalEntity.org_id == user.org_id)).first() is None:
            raise HTTPException(404, "Legal entity not found")
        final = {k: getattr(payload, k) if k in sent else getattr(notice, k) for k in ("category_id", "legal_entity_id")}
        if payload.confirm and not (final["category_id"] and final["legal_entity_id"]):
            raise HTTPException(422, "Choose a category and a legal entity before confirming.")

        before, after, anchors = {}, {}, False
        if "raised_by" in sent:
            raised_by.set_by_person(db, notice, payload.raised_by, actor_user_id=user.id)
        for name in sent - {"confirm", "deadline_facts", "raised_by"}:
            value = getattr(payload, name)
            if name == "parties" and value is not None:
                value = [{"name": p.name, "role": p.role} for p in value]
            old = getattr(notice, name)
            if old == value:
                continue
            before[name], after[name] = _jsonable(old), _jsonable(value)
            setattr(notice, name, value)
            anchors |= name in ("notice_date", "received_on", "served_on")
            if name == "priority":
                notice.priority_set_by = "person" if value else None
        if before:
            history.record(db, notice, action="notice.reviewed", kind="reviewed", actor_user_id=user.id,
                           body="Reviewer corrected " + ", ".join(sorted(before)), before=before, after=after)
            case_tracker.attach(db, notice, actor_user_id=user.id)
        if payload.deadline_facts is not None:
            deadlines.apply_notice_deadline(db, notice, payload.deadline_facts.model_dump(mode="json"),
                                            actor_user_id=user.id)
        elif anchors:
            deadlines.recount_after_anchor_change(db, notice, actor_user_id=user.id)
        if payload.confirm:
            checks.confirm_review(db, notice, actor_user_id=user.id)
            if notice.owner_user_id is None:
                routing.route_notice(db, notice, actor_user_id=user.id)
        else:
            checks.settle_review(db, notice, actor_user_id=user.id)
        return self._done(user, notice)

    def read_again(self, user: User, notice_id: str) -> s.NoticeDetail:
        db = self.db
        notice = access.get_visible_notice(db, user, notice_id, for_update=True)
        self._open_only(notice)
        if notice.review_state == "reading":
            raise HTTPException(409, "This notice is already being read.")
        if not db.scalar(select(func.count()).select_from(NoticeDocument).where(
                NoticeDocument.notice_id == notice.id)):
            raise HTTPException(409, "This notice has no document to read.")
        notice.review_state = "reading"
        history.record(db, notice, action="notice.read_again", kind="read_again", actor_user_id=user.id,
                       body="Reading the document again")
        notice.updated_by_user_id = user.id
        db.commit()  # the job must find the new state; queue_reading commits again
        reading.queue_reading(db, notice, actor_user_id=user.id)
        db.refresh(notice)
        return self.serialize_detail(user, notice)

    # ----------------------------------------------------------------- outgoing

    def create_outgoing(self, user: User, payload: s.NoticeOutgoingCreate) -> s.NoticeDetail:
        """Record a notice we send: Draft, routed like a received one, never owned by the filer."""
        db = self.db
        if db.scalars(select(LegalEntity.id).where(LegalEntity.id == payload.legal_entity_id,
                                                   LegalEntity.org_id == user.org_id)).first() is None:
            raise HTTPException(404, "Legal entity not found")
        cat = db.scalars(select(NoticeCategory).where(NoticeCategory.id == payload.category_id,
                                                      NoticeCategory.org_id == user.org_id)).first()
        if cat is None:
            raise HTTPException(404, "Category not found")
        if not cat.active:
            raise HTTPException(422, "That category is no longer in use.")
        fields = {"status": "draft", "subject": payload.subject, "counterparty_name": payload.counterparty_name,
                  "legal_entity_id": payload.legal_entity_id, "category_id": payload.category_id,
                  "notice_date": payload.notice_date, "summary": payload.summary}
        if payload.priority:
            fields.update(priority=payload.priority, priority_set_by="person")
        notice = register_notice(db, org_id=user.org_id, actor_user_id=user.id, direction="sent",
                                 source="outgoing", files=[], fields=fields, review_state="passed")
        notice = access.get_visible_notice(db, user, notice.id, for_update=True)
        routing.route_notice(db, notice, actor_user_id=user.id)
        case_tracker.attach(db, notice, actor_user_id=user.id)
        if payload.reply_deadline:
            deadlines.add_person_deadline(db, notice, due_date=payload.reply_deadline.due_date,
                                          title=payload.reply_deadline.title.strip(), actor_user_id=user.id)
        return self._done(user, notice)


def _jsonable(v):
    return v.isoformat() if isinstance(v, (date, datetime)) else v
