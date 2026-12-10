"""Court order PDF (spec 018 T066).

* court_case_order.storage_object_id (FK storage_object, SET NULL, indexed)
* court_provider_call.purpose allows 'order_document'

Revision ID: 0088_court_order_file
Revises: 0087_notice_workflow_pin
"""
import sqlalchemy as sa

from alembic import op

revision = "0088_court_order_file"
down_revision = "0087_notice_workflow_pin"
branch_labels = None
depends_on = None

CK = "ck_court_provider_call_purpose"
BASE = ("match", "schedule", "manual", "final_check", "link", "discovery", "order_text", "provider_check")


def _swap(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f(CK), "court_provider_call", type_="check")
    op.create_check_constraint(
        op.f(CK), "court_provider_call", "purpose IN (" + ", ".join(f"'{v}'" for v in values) + ")"
    )


def upgrade() -> None:
    op.add_column("court_case_order", sa.Column("storage_object_id", sa.String(36), nullable=True))
    op.create_foreign_key(
        "fk_court_case_order_storage_object_id", "court_case_order", "storage_object",
        ["storage_object_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_court_case_order_storage_object_id", "court_case_order", ["storage_object_id"])
    _swap((*BASE, "order_document"))


def downgrade() -> None:
    op.execute("UPDATE court_provider_call SET purpose = 'order_text' WHERE purpose = 'order_document'")
    _swap(BASE)
    op.drop_index("ix_court_case_order_storage_object_id", table_name="court_case_order")
    op.drop_constraint("fk_court_case_order_storage_object_id", "court_case_order", type_="foreignkey")
    op.drop_column("court_case_order", "storage_object_id")
