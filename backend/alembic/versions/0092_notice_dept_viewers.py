"""Notice department viewers (spec 018 T120, A5.17, A5.21).

Revision ID: 0092_notice_dept_viewers
Revises: 0091_notice_triggers
"""
import sqlalchemy as sa

from alembic import op

revision = "0092_notice_dept_viewers"
down_revision = "0091_notice_triggers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notice_department_viewer",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("created_by_user_id", sa.String(36)),
        sa.Column("updated_by_user_id", sa.String(36)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("department", sa.String(60), nullable=False),
        sa.UniqueConstraint("org_id", "user_id", "department", name="uq_notice_dept_viewer"),
    )
    for col in ("org_id", "user_id"):
        op.create_index(f"ix_notice_department_viewer_{col}", "notice_department_viewer", [col])


def downgrade() -> None:
    op.drop_table("notice_department_viewer")
