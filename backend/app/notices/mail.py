"""Legal notices that arrive by email (spec 018 FR-002/003/007).

The M365 poll and the Gmail sync each ask `is_legal_notice` once per new message; a yes
files the email (body + attachments) as a notice instead of an intake request.
"""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select

from app.notices.models import Notice, NoticeEvent
from app.notices.registration import IncomingFile, check_incoming_file, register_notice

logger = logging.getLogger(__name__)


def already_filed(db, org_id: str, external_message_id: str) -> Notice | None:
    return db.scalars(select(Notice).where(
        Notice.org_id == org_id, Notice.source_message_id == external_message_id,
    )).first()


def is_legal_notice(db, org_id: str, subject: str, body: str, attachment_names: list[str]) -> bool:
    """Gateway verdict. Any failure is False: the email then stays on the intake path."""
    from app.ai.gateway import AICallContext, gateway_for

    files = f"\n\nAttached files: {', '.join(attachment_names)}" if attachment_names else ""
    prompt = f"Subject: {subject}\n\n{body[:6000]}{files}"
    try:
        data = gateway_for(None).structured_sync(
            db, "notice_email_triage_agent", ctx=AICallContext(org_id=org_id),
            user_prompt=prompt, log_input={"user_prompt": prompt},
        ).data
        return bool(data.is_legal_notice)
    except Exception:
        logger.warning("notice_email_triage_agent failed; email stays on the intake path", exc_info=True)
        return False


def file_email_as_notice(
    db, *, org_id: str, from_email: str | None, subject: str, body: str,
    received_at: datetime | None, external_message_id: str,
    attachments: list[tuple[str, str, bytes]],
) -> dict:
    """Register the email as a received notice. Idempotent per source message.
    Attachments that fail the upload checks are listed on the registered event, never stored."""
    existing = already_filed(db, org_id, external_message_id)
    if existing:
        return {"id": existing.id, "ref": existing.ref, "deduped": True}

    header = (f"From: {from_email or 'unknown'}\nDate: {received_at.isoformat() if received_at else 'unknown'}\n"
              f"Subject: {subject}\n\n")
    files = [IncomingFile("email.txt", "text/plain", (header + body).encode("utf-8"), "email_body")]
    rejected: list[str] = []
    for name, mime, content in attachments:
        try:
            files.append(IncomingFile(name, check_incoming_file(name, mime, content), content, "attachment"))
        except HTTPException as exc:
            rejected.append(f"{name}: {exc.detail}")
    received_on = received_at.date() if received_at else None
    notice = register_notice(
        db, org_id=org_id, actor_user_id=None, direction="received", source="email",
        files=files, received_via="email", received_on=received_on,
        source_message_id=external_message_id,
    )
    if rejected:
        event = db.scalars(select(NoticeEvent).where(
            NoticeEvent.notice_id == notice.id, NoticeEvent.kind == "registered")).first()
        if event:
            event.body += "; not stored: " + "; ".join(rejected)
            db.commit()
    return {"id": notice.id, "ref": notice.ref, "deduped": False}
