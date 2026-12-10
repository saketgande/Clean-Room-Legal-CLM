"""Notice pins its workflow's steps (spec 018 A2.1 / A2.3, option C).

* notice.workflow_id (FK workflow, SET NULL), workflow_name, workflow_steps (pinned copy)

Revision ID: 0087_notice_workflow_pin
Revises: 0086_notice_simplified
"""
import sqlalchemy as sa

from alembic import op

revision = "0087_notice_workflow_pin"
down_revision = "0086_notice_simplified"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notice", sa.Column("workflow_id", sa.String(36), nullable=True))
    op.add_column("notice", sa.Column("workflow_name", sa.String(160), nullable=True))
    op.add_column("notice", sa.Column("workflow_steps", sa.JSON(), nullable=True))
    op.create_foreign_key(
        "fk_notice_workflow_id", "notice", "workflow", ["workflow_id"], ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_notice_workflow_id", "notice", ["workflow_id"])


def downgrade() -> None:
    op.drop_index("ix_notice_workflow_id", table_name="notice")
    op.drop_constraint("fk_notice_workflow_id", "notice", type_="foreignkey")
    op.drop_column("notice", "workflow_steps")
    op.drop_column("notice", "workflow_name")
    op.drop_column("notice", "workflow_id")
