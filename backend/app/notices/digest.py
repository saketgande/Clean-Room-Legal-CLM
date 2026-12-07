"""Weekly digest (spec 018 A5.18): one in-app notification per person with something, once per ISO week.
Titles only for cases the person can see (every query adds `visible_filter`). Email rows only when notice
emails are on. No AI. The caller (a Celery task) owns the commit."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.auth.models import Permission, Role, User
from app.core.config import settings
from app.core.enums import UserStatus
from app.notices import access, boards, case_status
from app.notices.court.models import CourtCase
from app.notices.models import Notice, NoticeHearing
from app.notifications.models import Notification
from app.notifications.once import notify_once

EVENT = "notice.weekly_digest"
BODY_MAX = 2000


def _read_holders(db: Session, org_id: str) -> set[str]:
    return set(db.scalars(select(User.id).join(User.roles).join(Role.permissions).where(
        User.org_id == org_id, User.status == UserStatus.ACTIVE, Permission.value == access.READ)))


def _title(n: Notice) -> str:
    return n.subject or f"Notice {n.ref}"


def _sections(db: Session, user: User, all_cases: bool) -> list[tuple[str, list[str]]]:
    today = case_status.local_today()
    vis = access.visible_filter(db, user)
    mine = and_(vis, or_(Notice.owner_user_id == user.id, Notice.business_contact_user_id == user.id))
    titles = {n.id: _title(n) for n in db.scalars(select(Notice).where(vis, Notice.status != "closed"))}
    week_end = today + timedelta(days=6)
    out = [
        ("Your hearings this week", [f"{h.on:%d %b}: {titles.get(h.notice_id, h.ref)}"
                                     for h in case_status.upcoming_hearings(db, mine, today, week_end)]),
        ("Outcomes to record", [_title(n) for n in db.scalars(select(Notice).where(
            mine, case_status.outcome_due_expr(today)))]),
        ("Actions and decisions due", [f"{a.title}: {a.step_name}" for a in boards._actions(db, user, "mine")[0]]),
        ("Court updates to review", [_title(n) for n in db.scalars(select(Notice).where(
            mine, Notice.status != "closed", boards._unreviewed_update()))]),
    ]
    if all_cases:
        since = today - timedelta(days=7)
        out += [
            ("New cases", [_title(n) for n in db.scalars(select(Notice).outerjoin(
                CourtCase, CourtCase.id == Notice.court_case_id).where(
                vis, case_status.filed_on_expr() >= since))]),
            ("Rulings recorded", [titles.get(n.id) or _title(n) for n in db.scalars(
                select(Notice).join(NoticeHearing, NoticeHearing.notice_id == Notice.id).where(
                    vis, NoticeHearing.result.is_not(None), NoticeHearing.hearing_date >= since))]),
            ("High-risk hearings this week", [
                f"{h.on:%d %b}: {titles.get(h.notice_id, h.ref)}"
                for h in case_status.upcoming_hearings(db, and_(vis, Notice.risk == "high"), today, week_end)]),
            ("Decisions waiting", [f"{a.title}: {a.step_name}" for a in boards._actions(db, user, "all")[0]
                                   if a.kind in ("decision", "approval")]),
        ]
    return [(h, lines) for h, lines in out if lines]


def _body(sections: list[tuple[str, list[str]]], link: str) -> str:
    lines = []
    for head, items in sections:
        lines.append(f"{head}:")
        lines += [f"- {i}" for i in items]
    tail = f"\n{link}"
    body = ""
    for i, line in enumerate(lines):
        room = BODY_MAX - len(tail) - 40  # keep room for "and n more"
        if len(body) + len(line) + 1 > room:
            return f"{body}and {len(lines) - i} more{tail}"
        body += line + "\n"
    return body.rstrip("\n") + tail


def run_weekly_digest(db: Session, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    iso = now.isocalendar()
    key = {"week": f"{iso.year}-W{iso.week:02d}"}
    base = settings.app_base_url.rstrip("/")
    sent = skipped = 0
    for org_id in set(db.scalars(select(Notice.org_id).where(Notice.status != "closed", Notice.deleted_at.is_(None)))):
        readers = _read_holders(db, org_id)
        owners = set(db.scalars(select(Notice.owner_user_id).where(
            Notice.org_id == org_id, Notice.status != "closed", Notice.deleted_at.is_(None),
            Notice.owner_user_id.is_not(None))))
        owners |= set(db.scalars(select(Notice.business_contact_user_id).where(
            Notice.org_id == org_id, Notice.status != "closed", Notice.deleted_at.is_(None),
            Notice.business_contact_user_id.is_not(None))))
        for uid in sorted(owners | readers):
            user = db.get(User, uid)
            if user is None or user.org_id != org_id or user.status != UserStatus.ACTIVE:
                continue
            sections = _sections(db, user, uid in readers)
            if not sections:
                skipped += 1
                continue
            link = f"{base}/notices/portfolio" if uid in readers else f"{base}/notices"
            body = _body(sections, link)
            subject = "Your notices this week"
            if not notify_once(db, org_id=org_id, user_id=uid, event_type=EVENT, subject=subject, body=body, key=key):
                continue
            sent += 1
            if settings.notice_emails_enabled:
                db.add(Notification(org_id=org_id, user_id=uid, channel="email", event_type=EVENT,
                                    subject=subject, body=body, status="queued", metadata_json=dict(key)))
    db.flush()
    return {"week": key["week"], "sent": sent, "nothing_to_say": skipped}
