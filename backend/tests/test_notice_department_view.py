"""Department viewers (spec 018 A5.17). Failure modes guarded: a viewer seeing another department, a viewer
who can act, a duplicate pair, and an unknown department."""

import pytest
from fastapi import HTTPException

from app.notices import access, admin_viewers
from app.notices.departments import department_options
from app.notices.exec_schemas import DeptViewerCreate
from tests import test_notice_actions as _base

env = _base.env


def _visible(env, user):
    from sqlalchemy import select

    from app.notices.models import Notice

    return set(env.db.scalars(select(Notice.id).where(access.visible_filter(env.db, user))))


def test_viewer_sees_only_their_department_or_business_contact_and_cannot_act(env):
    dept, other = department_options()[:2]
    me = env.person()
    env.perms["value"] = {"notice:assigned"}
    ours = env.notice(department=dept, subject="Ours")
    theirs = env.notice(department=other, subject="Theirs")
    contact = env.notice(department=other, business_contact_user_id=me.id, subject="Contact")
    admin_viewers.create_viewer(env.db, env.admin, DeptViewerCreate(user_id=me.id, department=dept))
    seen = _visible(env, me)
    assert {ours.id, contact.id} <= seen and theirs.id not in seen
    assert not access.can_act(env.perms["value"], me, ours)
    view = admin_viewers.department_view(env.db, me)
    assert {c.id for c in view.cases} == {ours.id, contact.id}


def test_admin_crud_and_409(env):
    me, dept = env.person(), department_options()[0]
    row = admin_viewers.create_viewer(env.db, env.admin, DeptViewerCreate(user_id=me.id, department=dept))
    assert [v.id for v in admin_viewers.list_viewers(env.db, env.org) if v.user.id == me.id] == [row.id]
    with pytest.raises(HTTPException) as e:
        admin_viewers.create_viewer(env.db, env.admin, DeptViewerCreate(user_id=me.id, department=dept))
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        admin_viewers.create_viewer(env.db, env.admin, DeptViewerCreate(user_id=me.id, department="Nope"))
    assert e.value.status_code == 422
    admin_viewers.delete_viewer(env.db, env.admin, row.id)
    assert not [v for v in admin_viewers.list_viewers(env.db, env.org) if v.user.id == me.id]
    with pytest.raises(HTTPException) as e:
        admin_viewers.delete_viewer(env.db, env.admin, row.id)
    assert e.value.status_code == 404
