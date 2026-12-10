"""Who may see and act on a notice (spec 018).

A notice nobody may see is a 404, never a 403: a 403 would confirm it exists.
"""

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.org_access import effective_permission_values
from app.intake.models import IntakeTeamMember
from app.notices.models import Notice, NoticeDepartmentViewer

READ, CREATE, UPDATE, ADMIN = "notice:read", "notice:create", "notice:update", "admin_panel:access"
NOT_FOUND = "Notice not found"
NOT_OWNER = "Only the notice's owner or the legal team can do this."


def viewer_permissions(db: Session, user: User) -> set[str]:
    return effective_permission_values(db, user=user)


def viewer(db: Session, user: User) -> dict:
    perms = viewer_permissions(db, user)
    return {
        "can_see_all": READ in perms,
        "can_create": CREATE in perms,
        "can_update": UPDATE in perms,
        "is_admin": ADMIN in perms,
    }


def visible_filter(db: Session, user: User):
    """Org + not deleted + (everything for notice:read, else owner, team member, the notice's business
    contact, or a department viewer of its department; the last two read only, `can_act` is unchanged)."""
    base = and_(Notice.org_id == user.org_id, Notice.deleted_at.is_(None))
    if READ in viewer_permissions(db, user):
        return base
    teams = select(IntakeTeamMember.team_id).where(
        IntakeTeamMember.org_id == user.org_id,
        IntakeTeamMember.user_id == user.id,
        IntakeTeamMember.active.is_(True),
    )
    depts = select(NoticeDepartmentViewer.department).where(
        NoticeDepartmentViewer.org_id == user.org_id, NoticeDepartmentViewer.user_id == user.id)
    return and_(base, or_(Notice.owner_user_id == user.id, Notice.team_id.in_(teams),
                          Notice.department.in_(depts), Notice.business_contact_user_id == user.id))


def get_visible_notice(db: Session, user: User, notice_id: str, *, for_update: bool = False) -> Notice:
    stmt = select(Notice).where(Notice.id == notice_id, visible_filter(db, user))
    if for_update:
        stmt = stmt.with_for_update()
    notice = db.scalars(stmt).first()
    if notice is None:
        raise HTTPException(404, NOT_FOUND)
    return notice


def can_act(perms: set[str], user: User, notice: Notice) -> bool:
    return UPDATE in perms or notice.owner_user_id == user.id


def require_act(db: Session, user: User, notice: Notice) -> set[str]:
    perms = viewer_permissions(db, user)
    if not can_act(perms, user, notice):
        raise HTTPException(403, NOT_OWNER)
    return perms


def require_queue_access(db: Session, user: User) -> None:
    if READ not in viewer_permissions(db, user):
        raise HTTPException(403, "You do not have access to this queue.")
