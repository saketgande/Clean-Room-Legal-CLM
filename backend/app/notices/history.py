"""The one way a notice mutation is recorded: an immutable audit row plus the
user-visible timeline entry, both in the caller's transaction (no commit here).

The notice timeline lives in `notice_event`, not `write_timeline_event`: it is
the notice's own append-only history and carries structured `data`.
"""

from app.core.audit import write_audit_log
from app.notices.models import Notice, NoticeEvent


def record(
    db, notice: Notice, *, action: str, kind: str, body: str, actor_user_id: str | None,
    before: dict | None = None, after: dict | None = None, data: dict | None = None,
) -> NoticeEvent:
    write_audit_log(
        db, action=action, resource_type="notice", resource_id=notice.id, org_id=notice.org_id,
        actor_user_id=actor_user_id, before=before, after=after, metadata=data,
    )
    event = NoticeEvent(
        org_id=notice.org_id, notice_id=notice.id, kind=kind, body=body,
        actor_user_id=actor_user_id, data=data,
    )
    db.add(event)
    return event
