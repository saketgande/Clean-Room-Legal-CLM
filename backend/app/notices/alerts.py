"""Notice alerts: one in-app row and one queued email per (person, kind, key), the
email carrying only what is safe to put in a mailbox, plus the acknowledgement watch.

Delivery of an alert is not an acknowledgement: only a person pressing Acknowledge is.
Nothing here commits except `deliver_queued_emails` (the caller owns the transaction).
"""

from __future__ import annotations

import html
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.auth.models import Permission, Role, User
from app.core.config import settings
from app.core.database import utcnow
from app.core.enums import UserStatus
from app.notices import history
from app.notices.models import Notice
from app.notifications.models import Notification
from app.notifications.once import notify_once

NOT_CHASED = ("responded", "closed")
DEFAULT_ACK_LIMIT_MINUTES = 1440


def admin_user_ids(db, org_id: str) -> list[str]:
    """Active users holding `admin_panel:access` through any role."""
    rows = db.scalars(
        select(User.id).join(User.roles).join(Role.permissions).where(
            User.org_id == org_id, User.status == UserStatus.ACTIVE, Permission.value == "admin_panel:access"
        )
    ).all()
    return sorted(set(rows))


def _body(notice: Notice, due: date | None) -> str:
    """Ref, title, due date and link only: no counterparty, no summary, no document text."""
    title = notice.subject or f"Notice {notice.ref}"
    when = f"Due {due:%d %b %Y}" if due else "No due date"
    return f"{notice.ref} | {title} | {when} | {settings.app_base_url.rstrip('/')}/notices/{notice.id}"


def _write(db, *, org_id: str, user_id: str, event_type: str, subject: str, body: str, key: dict[str, str]) -> bool:
    if not notify_once(db, org_id=org_id, user_id=user_id, event_type=event_type, subject=subject, body=body, key=key):
        return False
    db.add(Notification(
        org_id=org_id, user_id=user_id, channel="email", event_type=event_type, subject=subject[:500],
        body=body, status="queued", metadata_json=dict(key),
    ))
    db.flush()
    return True


def alert(
    db, *, org_id: str, user_id: str, notice: Notice | None, event_type: str, subject: str,
    due: date | None, key: dict[str, str],
) -> bool:
    """Tell one person, once per (user, event_type, key). True when written."""
    if notice is not None:
        key = {**key, "notice_id": notice.id}
    body = _body(notice, due) if notice is not None else subject
    if not _write(db, org_id=org_id, user_id=user_id, event_type=event_type, subject=subject, body=body, key=key):
        return False
    if notice is not None:
        history.record(db, notice, action="notice.alert_sent", kind="alert_sent", actor_user_id=None,
                       body=subject, data={"user_id": user_id, "event_type": event_type})
    return True


def alert_admins(db, *, org_id: str, event_type: str, subject: str, body: str, key: dict[str, str]) -> int:
    return sum(
        _write(db, org_id=org_id, user_id=uid, event_type=event_type, subject=subject, body=body, key=key)
        for uid in admin_user_ids(db, org_id)
    )


async def deliver_queued_emails(db, *, ids: list[str] | None = None, limit: int = 200, resend=None) -> dict:
    """Send queued notice emails; each row ends sent, mocked or failed (never stays queued)."""
    from app.integrations.resend import resend_client

    sender = resend or resend_client
    q = select(Notification).where(Notification.channel == "email", Notification.status == "queued",
                                   Notification.event_type.like("notice.%"))
    if ids:
        q = q.where(Notification.id.in_(ids))
    out = {"sent": 0, "mocked": 0, "failed": 0, "skipped": 0}
    if not settings.notice_emails_enabled:
        # Switched off: close every queued row now, so turning emails back on never sends a backlog.
        for n in db.scalars(q).all():
            n.status, n.error_message = "skipped", "Notice emails are switched off."
            out["skipped"] += 1
        db.commit()
        return out
    for n in db.scalars(q.order_by(Notification.created_at).limit(limit)).all():
        user = db.get(User, n.user_id) if n.user_id else None
        try:
            if user is None or not user.email:
                raise ValueError("The person has no email address.")
            res = await sender.send_email(
                to=user.email, subject=n.subject or "Legal notice",
                html=f"<p>{html.escape(n.body or '')}</p>",
            )
            n.status = "mocked" if res.status == "mocked" else "sent"
            n.provider_message_id, n.sent_at = res.provider_message_id, utcnow()
        except Exception as exc:  # one bad address must not stop the rest
            n.status, n.error_message = "failed", type(exc).__name__ + (f": {exc}" if isinstance(exc, ValueError) else "")
        out["failed" if n.status == "failed" else n.status] += 1
    db.commit()
    return out


def _escalation_recipients(db, notice: Notice) -> tuple[list[str], str]:
    """Team lead, else default team's lead, else admins."""
    from app.intake.teams import TeamService

    svc = TeamService(db)
    lead = svc.team_lead_user_id(team_id=notice.team_id) if notice.team_id else None
    if lead:
        return [lead], "team lead"
    default = svc.default_intake_team(org_id=notice.org_id)
    lead = svc.team_lead_user_id(team_id=default.id) if default else None
    if lead:
        return [lead], "default team lead"
    return admin_user_ids(db, notice.org_id), "admins"


def run_ack_watch(db, *, now: datetime | None = None) -> dict:
    """Remind the owner when the acknowledgement limit is reached; at twice the limit
    tell the lead. Each is stamped, so a re-run sends nothing new."""
    now = now or utcnow()
    rows = db.scalars(select(Notice).where(
        Notice.owner_user_id.is_not(None), Notice.acknowledged_at.is_(None), Notice.ack_due_at.is_not(None),
        Notice.ack_due_at <= now, Notice.status.not_in(NOT_CHASED), Notice.deleted_at.is_(None),
    )).all()
    reminded = escalated = 0
    for n in rows:
        if n.ack_reminded_at is None:
            n.ack_reminded_at = now
            alert(db, org_id=n.org_id, user_id=n.owner_user_id, notice=n, event_type="notice.ack_reminder",
                  subject=f"Please acknowledge notice {n.ref}", due=None, key={"stage": "ack_reminder"})
            history.record(db, n, action="notice.ack_reminded", kind="ack_reminded", actor_user_id=None,
                           body="Acknowledgement is overdue; the owner was reminded.")
            reminded += 1
        limit = n.ack_limit_minutes or DEFAULT_ACK_LIMIT_MINUTES
        if n.ack_escalated_at is None and now >= n.ack_due_at + timedelta(minutes=limit):
            n.ack_escalated_at = now
            who, label = _escalation_recipients(db, n)
            for uid in who:
                alert(db, org_id=n.org_id, user_id=uid, notice=n, event_type="notice.ack_escalated",
                      subject=f"Notice {n.ref} has not been acknowledged", due=None, key={"stage": "ack_escalated"})
            history.record(db, n, action="notice.ack_escalated", kind="ack_escalated", actor_user_id=None,
                           body=f"Still not acknowledged; the {label} was told.", data={"to": who})
            escalated += 1
    return {"reminded": reminded, "escalated": escalated}

