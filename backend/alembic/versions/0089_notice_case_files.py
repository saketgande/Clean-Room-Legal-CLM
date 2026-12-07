"""Notices v3: one case file per court case, scored identification (spec 018 T068, A3.2).

* court_case_candidate: score / identification / evidence / AI explanation / decided_by,
  status accepted->confirmed, dismissed->rejected, retrieved_at, search-row fields
* notice: uq_notice_org_court_case, merged_into_id, closure 'decided', method 'auto_identified'
* notice_document: document_date (+ source); court_case_order.retrieved_at

Downgrade does not restore the old received_on values: the "received today" the old accept
wrote was invented, so NULL stays.

Revision ID: 0089_notice_case_files
Revises: 0088_court_order_file
"""
import sqlalchemy as sa

from alembic import context, op

revision = "0089_notice_case_files"
down_revision = "0088_court_order_file"
branch_labels = None
depends_on = None

CAND = "court_case_candidate"
OLD_STATUS = ("pending", "linked", "accepted", "dismissed", "superseded")
NEW_STATUS = ("pending", "linked", "confirmed", "rejected", "superseded")
OLD_CLOSURE = ("closed", "not_ours", "moved_to_intake")
OLD_METHOD = ("cnr_verified", "case_number_match", "single_name_match", "confirmed_by_person")


def _in(col: str, values: tuple[str, ...], nullable: bool = True) -> str:
    sql = f"{col} IN (" + ", ".join(f"'{v}'" for v in values) + ")"
    return f"{col} IS NULL OR {sql}" if nullable else sql


def _swap(table: str, name: str, expr: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, expr)


def _relabel(table: str, name: str, expr: str, *updates: str) -> None:
    """Rename values the old and new constraints disagree on: drop, update, re-create."""
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    for sql in updates:
        op.execute(sql)
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, expr)


def check_no_shared_cases(conn) -> None:
    """Refuse to build the unique index over data it would reject."""
    rows = conn.execute(sa.text(
        "SELECT org_id, court_case_id, array_agg(id) FROM notice "
        "WHERE court_case_id IS NOT NULL AND deleted_at IS NULL "
        "GROUP BY org_id, court_case_id HAVING count(*) > 1"
    )).all()
    if rows:
        ids = ", ".join(i for r in rows for i in r[2])
        raise RuntimeError(
            f"Two live notices share a court case: {ids}. Merge or close one, then upgrade."
        )


def upgrade() -> None:
    conn = op.get_bind()
    if not context.is_offline_mode():  # --sql mode has no rows to read
        check_no_shared_cases(conn)

    json_empty = sa.text("'[]'")
    for col in ("evidence", "uncertainties", "missing", "matched_aliases"):
        op.add_column(CAND, sa.Column(col, sa.JSON(), nullable=False, server_default=json_empty))
    op.add_column(CAND, sa.Column("score", sa.Numeric(3, 2), nullable=True))
    op.add_column(CAND, sa.Column("identification", sa.String(12), nullable=True))
    op.add_column(CAND, sa.Column("our_role", sa.String(40), nullable=True))
    op.add_column(CAND, sa.Column("case_status", sa.String(200), nullable=True))
    for col in ("registration_date", "next_hearing_date", "decision_date"):
        op.add_column(CAND, sa.Column(col, sa.Date(), nullable=True))
    op.add_column(CAND, sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(CAND, sa.Column("ai_leaning", sa.String(10), nullable=True))
    op.add_column(CAND, sa.Column("ai_explanation", sa.Text(), nullable=True))
    op.add_column(CAND, sa.Column("ai_call_id", sa.String(36), nullable=True))
    op.add_column(CAND, sa.Column("decided_by", sa.String(6), nullable=True))
    op.add_column(CAND, sa.Column("decision_reason", sa.String(500), nullable=True))

    op.execute("UPDATE court_case_candidate SET retrieved_at = created_at")
    op.alter_column(CAND, "retrieved_at", nullable=False, server_default=sa.text("now()"))
    op.execute(
        "UPDATE court_case_candidate SET matched_aliases = json_build_array(matched_name) "
        "WHERE matched_name IS NOT NULL"
    )
    op.execute("UPDATE court_case_candidate SET decided_by = 'person' WHERE decided_by_user_id IS NOT NULL")
    # The old constraint forbids the new words, so it goes first; the data is relabelled with no
    # constraint on the column, then the new one is added (a test DB with no accepted rows hid this).
    _relabel(CAND, "status", _in("status", NEW_STATUS, nullable=False),
             "UPDATE court_case_candidate SET status = 'confirmed' WHERE status = 'accepted'",
             "UPDATE court_case_candidate SET status = 'rejected' WHERE status = 'dismissed'")
    op.create_check_constraint(
        op.f("ck_court_case_candidate_score"), CAND, "score IS NULL OR score BETWEEN 0 AND 1"
    )
    op.create_check_constraint(
        op.f("ck_court_case_candidate_identification"), CAND,
        _in("identification", ("identified", "needs_review", "unlikely")),
    )
    op.create_check_constraint(
        op.f("ck_court_case_candidate_ai_leaning"), CAND, _in("ai_leaning", ("ours", "not_ours", "unsure"))
    )
    op.create_check_constraint(
        op.f("ck_court_case_candidate_decided_by"), CAND, _in("decided_by", ("auto", "person"))
    )
    op.create_index(
        "ix_court_case_candidate_org_entity_status", CAND, ["org_id", "legal_entity_id", "status"]
    )

    op.create_index(
        "uq_notice_org_court_case", "notice", ["org_id", "court_case_id"], unique=True,
        postgresql_where=sa.text("court_case_id IS NOT NULL AND deleted_at IS NULL"),
    )
    op.add_column("notice", sa.Column("merged_into_id", sa.String(36), nullable=True))
    op.create_foreign_key(
        "fk_notice_merged_into_id", "notice", "notice", ["merged_into_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_notice_merged_into_id", "notice", ["merged_into_id"])
    _swap("notice", "closure_reason", _in("closure_reason", (*OLD_CLOSURE, "decided")))
    _swap("notice", "court_match_method", _in("court_match_method", (*OLD_METHOD, "auto_identified")))
    op.execute(
        "UPDATE notice SET received_on = NULL WHERE source = 'discovery' AND received_via IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM notice_document d WHERE d.notice_id = notice.id)"
    )

    op.add_column("notice_document", sa.Column("document_date", sa.Date(), nullable=True))
    op.add_column("notice_document", sa.Column("document_date_source", sa.String(10), nullable=True))
    op.create_check_constraint(
        op.f("ck_notice_document_document_date_source"), "notice_document",
        _in("document_date_source", ("reading", "person")),
    )
    op.add_column("court_case_order", sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("court_case_order", "retrieved_at")
    op.drop_constraint(op.f("ck_notice_document_document_date_source"), "notice_document", type_="check")
    op.drop_column("notice_document", "document_date_source")
    op.drop_column("notice_document", "document_date")

    op.execute("UPDATE notice SET court_match_method = 'confirmed_by_person' WHERE court_match_method = 'auto_identified'")
    op.execute("UPDATE notice SET closure_reason = 'closed' WHERE closure_reason = 'decided'")
    _swap("notice", "court_match_method", _in("court_match_method", OLD_METHOD))
    _swap("notice", "closure_reason", _in("closure_reason", OLD_CLOSURE))
    op.drop_index("ix_notice_merged_into_id", "notice")
    op.drop_constraint("fk_notice_merged_into_id", "notice", type_="foreignkey")
    op.drop_column("notice", "merged_into_id")
    op.drop_index("uq_notice_org_court_case", "notice")

    op.drop_index("ix_court_case_candidate_org_entity_status", CAND)
    for name in ("decided_by", "ai_leaning", "identification", "score"):
        op.drop_constraint(op.f(f"ck_court_case_candidate_{name}"), CAND, type_="check")
    _relabel(CAND, "status", _in("status", OLD_STATUS, nullable=False),
             "UPDATE court_case_candidate SET status = 'accepted' WHERE status = 'confirmed'",
             "UPDATE court_case_candidate SET status = 'dismissed' WHERE status = 'rejected'")
    for col in (
        "decision_reason", "decided_by", "ai_call_id", "ai_explanation", "ai_leaning", "retrieved_at",
        "decision_date", "next_hearing_date", "registration_date", "case_status", "our_role",
        "identification", "score", "matched_aliases", "missing", "uncertainties", "evidence",
    ):
        op.drop_column(CAND, col)
