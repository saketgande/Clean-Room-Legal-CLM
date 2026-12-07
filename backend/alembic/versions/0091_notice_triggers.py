"""Notice workflow triggers and runs (spec 018 T110, A5.12-A5.13, A5.21).

* notice_run: a workflow started by an event other than opening; unique per event
* data: criteria.trigger = 'opened' on existing notice workflows

Revision ID: 0091_notice_triggers
Revises: 0090_notice_hearings
"""
import json

import sqlalchemy as sa

from alembic import context, op

revision = "0091_notice_triggers"
down_revision = "0090_notice_hearings"
branch_labels = None
depends_on = None

TRIGGERS = ("hearing_upcoming", "order_direction", "ruling_against", "settlement_offer")
STATUSES = ("open", "done", "cancelled")


def _in(col: str, values) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def _set_trigger(add: bool) -> None:
    if context.is_offline_mode():
        return  # ponytail: --sql mode can't select rows; run online (alembic upgrade)
    bind = op.get_bind()
    for fid, criteria in bind.execute(sa.text("SELECT id, criteria FROM workflow")).fetchall():
        if not isinstance(criteria, dict):
            continue
        used = criteria.get("used_for")
        if not (used and isinstance(used[0], dict) and used[0].get("form") == "notice"):
            continue
        new = dict(criteria)
        if add:
            if "trigger" in new:
                continue
            new["trigger"] = "opened"
        else:
            new.pop("trigger", None)
            new.pop("trigger_days", None)
        if new != criteria:
            bind.execute(
                sa.text("UPDATE workflow SET criteria = CAST(:c AS json) WHERE id = :i"),
                {"c": json.dumps(new), "i": fid},
            )


def upgrade() -> None:
    op.create_table(
        "notice_run",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("created_by_user_id", sa.String(36)),
        sa.Column("updated_by_user_id", sa.String(36)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "notice_id", sa.String(36), sa.ForeignKey("notice.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("workflow_id", sa.String(36), sa.ForeignKey("workflow.id", ondelete="SET NULL")),
        sa.Column("workflow_name", sa.String(160)),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("trigger_ref", sa.String(36)),
        sa.Column("anchor_date", sa.Date()),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="open"),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(_in("trigger", TRIGGERS), name=op.f("ck_notice_run_trigger")),
        sa.CheckConstraint(_in("status", STATUSES), name=op.f("ck_notice_run_status")),
        sa.UniqueConstraint("notice_id", "trigger", "trigger_ref", name="uq_notice_run_event"),
    )
    for col in ("org_id", "notice_id", "workflow_id"):
        op.create_index(f"ix_notice_run_{col}", "notice_run", [col])
    op.create_index("ix_notice_run_org_status", "notice_run", ["org_id", "status"])
    _set_trigger(True)


def downgrade() -> None:
    _set_trigger(False)
    op.drop_table("notice_run")
