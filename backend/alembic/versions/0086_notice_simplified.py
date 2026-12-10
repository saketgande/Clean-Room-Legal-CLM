"""Notices, simplified module (spec 018 A2.1): who raised it, page refs, request link, cost per entity.

* notice.raised_by / raised_by_source / raised_by_reason (backfilled from direction)
* notice_document.page_map
* intake_request.notice_id (backfilled from notice.intake_request_id)
* court_provider_call.legal_entity_id

Revision ID: 0086_notice_simplified
Revises: 0085_notice_assigned_perm
"""
import sqlalchemy as sa

from alembic import op

revision = "0086_notice_simplified"
down_revision = "0085_notice_assigned_perm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notice", sa.Column("raised_by", sa.String(4), nullable=False, server_default="them"))
    op.add_column(
        "notice", sa.Column("raised_by_source", sa.String(6), nullable=False, server_default="auto")
    )
    op.add_column("notice", sa.Column("raised_by_reason", sa.String(300), nullable=True))
    op.execute(
        "UPDATE notice SET raised_by = CASE WHEN direction = 'sent' THEN 'us' ELSE 'them' END, "
        "raised_by_reason = CASE WHEN direction = 'sent' THEN 'We sent this notice.' "
        "ELSE 'We received this notice.' END"
    )
    op.create_check_constraint("ck_notice_raised_by", "notice", "raised_by IN ('us', 'them')")
    op.create_check_constraint(
        "ck_notice_raised_by_source", "notice", "raised_by_source IN ('auto', 'person')"
    )
    op.create_index("ix_notice_org_raised_by", "notice", ["org_id", "raised_by"])

    op.add_column("notice_document", sa.Column("page_map", sa.JSON(), nullable=True))

    op.add_column("intake_request", sa.Column("notice_id", sa.String(36), nullable=True))
    op.create_foreign_key(
        "fk_intake_request_notice_id", "intake_request", "notice", ["notice_id"], ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_intake_request_notice_id", "intake_request", ["notice_id"])
    op.execute(
        "UPDATE intake_request r SET notice_id = n.id FROM notice n WHERE n.intake_request_id = r.id"
    )

    op.add_column("court_provider_call", sa.Column("legal_entity_id", sa.String(36), nullable=True))
    op.create_foreign_key(
        "fk_court_provider_call_legal_entity_id", "court_provider_call", "legal_entity",
        ["legal_entity_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index(
        "ix_court_provider_call_legal_entity_id", "court_provider_call", ["legal_entity_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_court_provider_call_legal_entity_id", table_name="court_provider_call")
    op.drop_constraint(
        "fk_court_provider_call_legal_entity_id", "court_provider_call", type_="foreignkey"
    )
    op.drop_column("court_provider_call", "legal_entity_id")

    op.drop_index("ix_intake_request_notice_id", table_name="intake_request")
    op.drop_constraint("fk_intake_request_notice_id", "intake_request", type_="foreignkey")
    op.drop_column("intake_request", "notice_id")

    op.drop_column("notice_document", "page_map")

    op.drop_index("ix_notice_org_raised_by", table_name="notice")
    op.drop_constraint("ck_notice_raised_by_source", "notice", type_="check")
    op.drop_constraint("ck_notice_raised_by", "notice", type_="check")
    op.drop_column("notice", "raised_by_reason")
    op.drop_column("notice", "raised_by_source")
    op.drop_column("notice", "raised_by")
