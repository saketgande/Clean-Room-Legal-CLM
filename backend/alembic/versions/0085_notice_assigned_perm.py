"""Grant notice:assigned (and VIEW on the notice screens) to built-in roles in existing orgs.

Spec 018 FR-100: a person named on a notice can see it without ``notice:read``.
``DEFAULT_ROLE_PERMISSIONS`` only reaches new orgs, so this gives the same grants to
existing ones: ``notice:assigned`` to the built-in roles whose default set has it
(admin, member, legal_reviewer, approver), then a root-level VIEW ``role_screen_access`` row on ``notices`` and
``notice_detail`` for each such role that has no live root row for the screen.

Additive and idempotent, like 0045/0077; no app imports, literal SQL only.

Downgrade removes the ``notice:assigned`` grants and the permission row, and the VIEW
rows on those two screens for roles that do not hold ``notice:read``. A VIEW row an
admin created by hand for such a role is indistinguishable from ours and goes too
(they could not reach the notice data without a notice permission anyway).

Revision ID: 0085_notice_assigned_perm
Revises: 0084_notice_court_sync
"""
import uuid

import sqlalchemy as sa

from alembic import context, op

revision = "0085_notice_assigned_perm"
down_revision = "0084_notice_court_sync"
branch_labels = None
depends_on = None

PERM = "notice:assigned"
ROLES = ["admin", "member", "legal_reviewer", "approver"]
SCREENS = ["notices", "notice_detail"]

HOLDERS = (
    "SELECT rp.role_id FROM role_permission rp JOIN permission p ON p.id = rp.permission_id "
    "WHERE p.value = :perm"
)


def upgrade() -> None:
    if context.is_offline_mode():
        return
    bind = op.get_bind()
    pid = bind.execute(sa.text("SELECT id FROM permission WHERE value = :v"), {"v": PERM}).scalar()
    if pid is None:
        pid = str(uuid.uuid4())
        bind.execute(
            sa.text("INSERT INTO permission (id, value, created_at, updated_at) VALUES (:id, :v, now(), now())"),
            {"id": pid, "v": PERM},
        )
    bind.execute(
        sa.text(
            "INSERT INTO role_permission (role_id, permission_id) "
            "SELECT r.id, :pid FROM role r WHERE r.name = ANY(:names) ON CONFLICT DO NOTHING"
        ),
        {"pid": pid, "names": ROLES},
    )
    # One VIEW row per (holder role, screen) with no live root-level row; org comes from the role.
    rows = bind.execute(
        sa.text(
            f"SELECT r.id, r.org_id, s.id FROM role r CROSS JOIN screen s "
            f"WHERE r.id IN ({HOLDERS}) AND s.code = ANY(:screens) AND s.deleted_at IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM role_screen_access a WHERE a.role_id = r.id "
            "AND a.screen_id = s.id AND a.org_unit_id IS NULL AND a.deleted_at IS NULL)"
        ),
        {"perm": PERM, "screens": SCREENS},
    ).fetchall()
    level = bind.execute(sa.text("SELECT id FROM action_level WHERE code = 'VIEW'")).scalar()
    for role_id, org_id, screen_id in rows if level else []:
        bind.execute(
            sa.text(
                "INSERT INTO role_screen_access (id, org_id, role_id, screen_id, org_unit_id, "
                "max_action_level_id, created_at, updated_at, legal_hold) "
                "VALUES (:id, :org, :role, :screen, NULL, :level, now(), now(), FALSE)"
            ),
            {"id": str(uuid.uuid4()), "org": org_id, "role": role_id, "screen": screen_id, "level": level},
        )


def downgrade() -> None:
    if context.is_offline_mode():
        return
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "DELETE FROM role_screen_access a USING screen s, action_level l "
            "WHERE s.id = a.screen_id AND l.id = a.max_action_level_id "
            "AND s.code = ANY(:screens) AND l.code = 'VIEW' AND a.org_unit_id IS NULL "
            f"AND a.role_id IN ({HOLDERS}) "
            "AND a.role_id NOT IN (SELECT rp.role_id FROM role_permission rp "
            "JOIN permission p ON p.id = rp.permission_id WHERE p.value = 'notice:read')"
        ),
        {"screens": SCREENS, "perm": PERM},
    )
    bind.execute(
        sa.text(
            "DELETE FROM role_permission WHERE permission_id IN (SELECT id FROM permission WHERE value = :perm)"
        ),
        {"perm": PERM},
    )
    bind.execute(sa.text("DELETE FROM permission WHERE value = :perm"), {"perm": PERM})
