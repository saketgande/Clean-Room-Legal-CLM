"""Comments on an intake request itself (not only on its workflow run).

Revision ID: 0093_intake_comment
Revises: 0092_notice_dept_viewers
"""
import sqlalchemy as sa

from alembic import op

revision = "0093_intake_comment"
down_revision = "0092_notice_dept_viewers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "intake_comment",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("created_by_user_id", sa.String(36)),
        sa.Column("updated_by_user_id", sa.String(36)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_id", sa.String(36), sa.ForeignKey("intake_request.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("visibility", sa.String(20), nullable=False, server_default="internal"),
    )
    for col in ("org_id", "request_id"):
        op.create_index(f"ix_intake_comment_{col}", "intake_comment", [col])


def downgrade() -> None:
    op.drop_table("intake_comment")
