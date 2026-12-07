"""Department viewers (spec 018 A5.17): who may read a department's cases, and what their page lists."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.audit import write_audit_log
from app.notices import boards
from app.notices import schemas as s
from app.notices.departments import department_options
from app.notices.exec_schemas import DeptViewer, DeptViewerCreate, NoticeDepartmentView
from app.notices.models import Notice, NoticeDepartmentViewer

PAGES_MAX = 5  # ponytail: the page shows the first 500 cases (5 x 100); add paging if a department is bigger.


def _out(db: Session, row: NoticeDepartmentViewer) -> DeptViewer:
    u = db.get(User, row.user_id)
    return DeptViewer(id=row.id, user=s.NamedRef(id=u.id, name=u.full_name or u.email), department=row.department)


def list_viewers(db: Session, org_id: str) -> list[DeptViewer]:
    return [_out(db, r) for r in db.scalars(select(NoticeDepartmentViewer).where(
        NoticeDepartmentViewer.org_id == org_id).order_by(NoticeDepartmentViewer.department,
                                                          NoticeDepartmentViewer.created_at))]


def create_viewer(db: Session, admin: User, payload: DeptViewerCreate) -> DeptViewer:
    if payload.department not in department_options():
        raise HTTPException(422, "Pick one of the departments.")
    target = db.scalars(select(User).where(User.id == payload.user_id, User.org_id == admin.org_id)).first()
    if target is None:
        raise HTTPException(404, "User not found")
    if db.scalar(select(NoticeDepartmentViewer.id).where(
            NoticeDepartmentViewer.org_id == admin.org_id, NoticeDepartmentViewer.user_id == target.id,
            NoticeDepartmentViewer.department == payload.department)):
        raise HTTPException(409, "That person already views this department.")
    row = NoticeDepartmentViewer(org_id=admin.org_id, user_id=target.id, department=payload.department)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "That person already views this department.") from None
    write_audit_log(db, action="notice.department_viewer_added", resource_type="notice_department_viewer",
                    resource_id=row.id, org_id=admin.org_id, actor_user_id=admin.id,
                    after={"user_id": target.id, "department": row.department})
    db.commit()
    return _out(db, row)


def delete_viewer(db: Session, admin: User, viewer_id: str) -> None:
    row = db.scalars(select(NoticeDepartmentViewer).where(
        NoticeDepartmentViewer.id == viewer_id, NoticeDepartmentViewer.org_id == admin.org_id)).first()
    if row is None:
        raise HTTPException(404, "Department viewer not found")
    write_audit_log(db, action="notice.department_viewer_removed", resource_type="notice_department_viewer",
                    resource_id=row.id, org_id=admin.org_id, actor_user_id=admin.id,
                    before={"user_id": row.user_id, "department": row.department})
    db.delete(row)
    db.commit()


def department_view(db: Session, user: User) -> NoticeDepartmentView:
    """Open cases of the viewer's departments or where they are the business contact, and the steps assigned
    to them. Rows come from the cases list (already limited by `visible_filter`), cut to those ids."""
    depts = set(db.scalars(select(NoticeDepartmentViewer.department).where(
        NoticeDepartmentViewer.org_id == user.org_id, NoticeDepartmentViewer.user_id == user.id)))
    mine = set(db.scalars(select(Notice.id).where(
        Notice.org_id == user.org_id, Notice.deleted_at.is_(None), Notice.status != "closed",
        (Notice.department.in_(depts or {""})) | (Notice.business_contact_user_id == user.id))))
    rows: list[s.CaseRow] = []
    for page in range(1, PAGES_MAX + 1):
        got = boards.cases(db, user, s.CaseListParams(state="active", page=page, page_size=100))
        rows += [r for r in got.items if r.id in mine]
        if page * 100 >= got.total:
            break
    return NoticeDepartmentView(cases=rows, actions=boards._actions(db, user, "mine")[0])
