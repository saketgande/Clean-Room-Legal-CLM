"""Legal notices rebuilt around court-record sync (spec 018).

Drops notice, notice_document and notice_event (all rows are lost by design,
FR-009) and creates the new notice shape plus the court tables. The sequence
notice_ref_seq is kept both ways so a notice ID is never reused (FR-002).
Adds legal_entity.aliases and intake_team_member.is_lead.

Downgrade drops the 13 tables and recreates the three old notice tables as they
stood at 0083, empty: the data is not restored.

Revision ID: 0084_notice_court_sync
Revises: 0080_merge_drl_saket
"""
import sqlalchemy as sa

from alembic import op

revision = "0084_notice_court_sync"
down_revision = "0080_merge_drl_saket"
branch_labels = None
depends_on = None

LEVELS = ("SC", "HC", "DC", "TRIBUNAL")
PRIOS = ("Critical", "High", "Medium", "Low")
NOW = sa.text("now()")


def _list(v) -> str:
    return ", ".join(repr(x) for x in v)


def chk(table: str, name: str, expr: str) -> sa.CheckConstraint:
    # env.py's naming convention would prefix a plain name, so pin the full one.
    return sa.CheckConstraint(expr, name=op.f(f"ck_{table}_{name}"))


def enum(table: str, col: str, values, *, nullable: bool = False, name: str | None = None):
    expr = f"{col} IN ({_list(values)})"
    if nullable:
        expr = f"{col} IS NULL OR {expr}"
    return chk(table, name or col, expr)


def ts(name: str, *, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def fk(name: str, target: str, *, ondelete: str | None = None, nullable: bool = True):
    return sa.Column(
        name, sa.String(36), sa.ForeignKey(target, ondelete=ondelete), nullable=nullable
    )


def jlist(name: str) -> sa.Column:
    return sa.Column(name, sa.JSON(), nullable=False, server_default=sa.text("'[]'"))


def flag(name: str, default: str) -> sa.Column:
    return sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.text(default))


def num(name: str, default: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.Integer(), nullable=nullable, server_default=sa.text(default))


def std(*, actor: bool = True) -> list[sa.Column]:
    cols = [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
    ]
    if actor:
        cols += [
            sa.Column("created_by_user_id", sa.String(36), nullable=True),
            sa.Column("updated_by_user_id", sa.String(36), nullable=True),
        ]
    cols += [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]
    return cols


def create(table: str, *items, indexed: tuple[str, ...] = ()) -> None:
    """create_table + ix_<table>_<col> on org_id, every FK column and `indexed`."""
    op.create_table(table, *items)
    cols = {i.name: i for i in items if isinstance(i, sa.Column)}
    for name, col in cols.items():
        if name == "org_id" or col.foreign_keys or name in indexed:
            op.create_index(f"ix_{table}_{name}", table, [name])


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS notice_ref_seq START WITH 1001")
    op.execute("DROP TABLE IF EXISTS notice_event")
    op.execute("DROP TABLE IF EXISTS notice_document")
    op.execute("DROP TABLE IF EXISTS notice")

    create(
        "notice_category",
        *std(),
        sa.Column("key", sa.String(60), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.String(500)),
        flag("active", "true"),
        num("sort_order", "100"),
        sa.UniqueConstraint("org_id", "key", name="uq_notice_category_org_key"),
    )
    op.create_index(
        "uq_notice_category_org_name", "notice_category",
        ["org_id", sa.text("lower(name)")], unique=True,
    )

    create(
        "notice_routing_rule",
        *std(),
        sa.Column("name", sa.String(120), nullable=False),
        fk("cond_category_id", "notice_category.id", ondelete="RESTRICT"),
        fk("cond_legal_entity_id", "legal_entity.id", ondelete="RESTRICT"),
        sa.Column("cond_court_level", sa.String(10)),
        sa.Column("cond_priority", sa.String(20)),
        fk("team_id", "intake_team.id", ondelete="RESTRICT", nullable=False),
        sa.Column("ack_limit_minutes", sa.Integer(), nullable=False),
        sa.Column("priority", sa.String(20), nullable=False),
        num("sort_order", "100"),
        flag("active", "true"),
        enum("notice_routing_rule", "cond_court_level", LEVELS, nullable=True),
        enum("notice_routing_rule", "cond_priority", PRIOS, nullable=True),
        chk("notice_routing_rule", "ack_limit", "ack_limit_minutes BETWEEN 15 AND 43200"),
        enum("notice_routing_rule", "priority", PRIOS),
    )
    op.create_index(
        "ix_notice_routing_rule_org_active_sort", "notice_routing_rule",
        ["org_id", "active", "sort_order"],
    )

    create(
        "court_case",
        *std(),
        sa.Column("provider", sa.String(30), nullable=False, server_default=sa.text("'ecourtsindia'")),
        sa.Column("provider_case_id", sa.String(32), nullable=False),
        sa.Column("is_official_cnr", sa.Boolean(), nullable=False),
        sa.Column("court_level", sa.String(10)),
        sa.Column("court_name", sa.String(300)),
        sa.Column("court_code", sa.String(60)),
        sa.Column("case_number", sa.String(120)),
        sa.Column("case_type", sa.String(120)),
        sa.Column("filing_year", sa.Integer()),
        sa.Column("filing_date", sa.Date()),
        sa.Column("title", sa.String(500)),
        sa.Column("status", sa.String(200)),
        sa.Column("stage", sa.String(200)),
        sa.Column("disposal_type", sa.String(200)),
        sa.Column("next_hearing_date", sa.Date()),
        sa.Column("last_hearing_date", sa.Date()),
        sa.Column("decision_date", sa.Date()),
        jlist("judges"),
        jlist("parties"),
        jlist("advocates"),
        sa.Column("court_number", sa.String(60)),
        sa.Column("record", sa.JSON()),
        ts("provider_updated_at"),
        ts("last_checked_at"),
        ts("last_success_at"),
        sa.Column("sync_state", sa.String(20), nullable=False, server_default=sa.text("'not_verified'")),
        num("consecutive_failures", "0"),
        sa.Column("last_error_code", sa.String(40)),
        sa.Column("check_frequency", sa.String(10), nullable=False, server_default=sa.text("'daily'")),
        sa.Column("disposed_on", sa.Date()),
        num("final_checks_done", "0"),
        sa.Column("stopped_reason", sa.String(40)),
        sa.UniqueConstraint(
            "org_id", "provider", "provider_case_id", name="uq_court_case_org_provider_id"
        ),
        enum("court_case", "court_level", LEVELS, nullable=True),
        enum("court_case", "sync_state", ("not_verified", "ok", "stale", "failing")),
        enum("court_case", "check_frequency", ("daily", "weekly", "stopped")),
        chk("court_case", "final_checks", "final_checks_done BETWEEN 0 AND 2"),
        enum("court_case", "stopped_reason", ("disposed", "no_open_notices"), nullable=True),
    )
    op.create_index("ix_court_case_org_next_hearing", "court_case", ["org_id", "next_hearing_date"])
    op.create_index("ix_court_case_org_sync_state", "court_case", ["org_id", "sync_state"])

    create(
        "court_sync_run",
        *std(),
        fk("court_case_id", "court_case.id", ondelete="RESTRICT", nullable=False),
        sa.Column("trigger", sa.String(15), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("result", sa.String(10)),
        sa.Column("error_code", sa.String(40)),
        sa.Column("error_message", sa.Text()),
        fk("requested_by_user_id", "user.id"),
        ts("queued_at", nullable=False),
        ts("started_at"),
        ts("refresh_requested_at"),
        ts("finished_at"),
        sa.Column("cost_inr", sa.Numeric(12, 4), nullable=False, server_default=sa.text("0")),
        jlist("fields_changed"),
        flag("refetch_requested", "false"),
        enum("court_sync_run", "trigger", ("schedule", "manual", "match", "final_check", "link")),
        enum("court_sync_run", "status", ("queued", "refreshing", "reading", "done", "failed")),
        enum("court_sync_run", "result", ("updated", "unchanged", "failed"), nullable=True),
    )
    op.create_index("ix_court_sync_run_case_queued", "court_sync_run", ["court_case_id", "queued_at"])
    op.create_index(
        "ix_court_sync_run_manual", "court_sync_run", ["requested_by_user_id", "queued_at"],
        postgresql_where=sa.text("trigger = 'manual'"),
    )
    op.create_index(
        "uq_court_sync_run_active", "court_sync_run", ["court_case_id"], unique=True,
        postgresql_where=sa.text("status IN ('queued','refreshing','reading')"),
    )

    create(
        "court_case_order",
        *std(),
        fk("court_case_id", "court_case.id", ondelete="RESTRICT", nullable=False),
        sa.Column("provider_order_ref", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("order_date", sa.Date()),
        sa.Column("description", sa.Text()),
        fk("first_seen_run_id", "court_sync_run.id", ondelete="SET NULL"),
        flag("baseline", "false"),
        sa.Column("text_state", sa.String(12), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("text", sa.Text()),
        ts("text_fetched_at"),
        sa.Column("deadline_state", sa.String(12), nullable=False, server_default=sa.text("'pending'")),
        sa.UniqueConstraint("court_case_id", "provider_order_ref", name="uq_court_case_order_ref"),
        enum("court_case_order", "kind", ("interim", "judgment")),
        enum("court_case_order", "text_state", ("pending", "fetched", "unavailable", "skipped")),
        enum(
            "court_case_order", "deadline_state",
            ("pending", "read", "none_found", "failed", "no_text", "skipped"),
        ),
    )

    create(
        "court_case_change",
        *std(),
        fk("court_case_id", "court_case.id", ondelete="RESTRICT", nullable=False),
        fk("sync_run_id", "court_sync_run.id", ondelete="SET NULL"),
        sa.Column("field", sa.String(80), nullable=False),
        sa.Column("old_value", sa.JSON()),
        sa.Column("new_value", sa.JSON()),
        sa.Column("source", sa.String(15), nullable=False),
        fk("changed_by_user_id", "user.id"),
        ts("provider_updated_at"),
        ts("fetched_at", nullable=False),
        sa.Column("alert_kind", sa.String(20)),
        ts("alerted_at"),
        enum("court_case_change", "source", ("court_record", "person")),
        enum("court_case_change", "alert_kind", ("hearing", "order", "status", "stage"), nullable=True),
    )
    op.create_index(
        "ix_court_case_change_case_created", "court_case_change", ["court_case_id", "created_at"]
    )

    create(
        "notice",
        *std(),
        sa.Column(
            "ref", sa.String(20), nullable=False,
            server_default=sa.text("'NOT-' || nextval('notice_ref_seq')"),
        ),
        sa.Column("direction", sa.String(10), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("source_message_id", sa.String(255)),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'open'")),
        sa.Column("closure_reason", sa.String(20)),
        sa.Column("closure_note", sa.Text()),
        ts("closed_at"),
        fk("closed_by_user_id", "user.id"),
        sa.Column("received_via", sa.String(20)),
        sa.Column("received_on", sa.Date()),
        sa.Column("served_on", sa.Date()),
        sa.Column("notice_date", sa.Date()),
        sa.Column("subject", sa.String(300)),
        sa.Column("summary", sa.Text()),
        sa.Column("counterparty_name", sa.String(300)),
        fk("category_id", "notice_category.id", ondelete="RESTRICT"),
        fk("legal_entity_id", "legal_entity.id", ondelete="RESTRICT"),
        sa.Column("court_name", sa.String(300)),
        sa.Column("court_level", sa.String(10)),
        sa.Column("case_number", sa.String(120)),
        sa.Column("case_type", sa.String(120)),
        sa.Column("case_year", sa.Integer()),
        sa.Column("printed_cnr", sa.String(32)),
        jlist("parties"),
        fk("court_case_id", "court_case.id", ondelete="SET NULL"),
        sa.Column("court_match_state", sa.String(20), nullable=False, server_default=sa.text("'none'")),
        sa.Column("court_match_method", sa.String(30)),
        sa.Column("court_match_reason", sa.Text()),
        ts("court_match_queued_at"),
        num("court_match_attempts", "0"),
        fk("court_linked_by_user_id", "user.id"),
        ts("court_linked_at"),
        sa.Column("priority", sa.String(20)),
        sa.Column("priority_set_by", sa.String(10)),
        fk("team_id", "intake_team.id", ondelete="SET NULL"),
        fk("owner_user_id", "user.id"),
        fk("routing_rule_id", "notice_routing_rule.id", ondelete="SET NULL"),
        sa.Column("routed_via", sa.String(20)),
        ts("routed_at"),
        sa.Column("ack_limit_minutes", sa.Integer()),
        ts("ack_due_at"),
        ts("acknowledged_at"),
        fk("acknowledged_by_user_id", "user.id"),
        sa.Column("acknowledged_channel", sa.String(10)),
        ts("ack_reminded_at"),
        ts("ack_escalated_at"),
        sa.Column("review_state", sa.String(20), nullable=False),
        jlist("failed_checks"),
        sa.Column("review_reason", sa.Text()),
        fk("reviewed_by_user_id", "user.id"),
        ts("reviewed_at"),
        sa.Column("reading", sa.JSON()),
        sa.Column("deadline_facts", sa.JSON()),
        sa.Column("draft_reply", sa.Text()),
        ts("draft_reply_at"),
        sa.Column("draft_reply_generated", sa.Boolean()),
        sa.Column("response_summary", sa.Text()),
        sa.Column("responded_on", sa.Date()),
        ts("responded_at"),
        fk("responded_by_user_id", "user.id"),
        fk("intake_request_id", "intake_request.id", ondelete="SET NULL"),
        fk("possible_duplicate_of_id", "notice.id", ondelete="SET NULL"),
        ts("deleted_at"),
        sa.Column("deleted_by_user_id", sa.String(36)),
        flag("legal_hold", "false"),
        sa.UniqueConstraint("org_id", "ref", name="uq_notice_org_ref"),
        enum("notice", "direction", ("received", "sent")),
        enum("notice", "source", ("upload", "email", "discovery", "outgoing")),
        enum(
            "notice", "status",
            ("draft", "open", "acknowledged", "responded", "escalated", "closed"),
        ),
        enum("notice", "closure_reason", ("closed", "not_ours", "moved_to_intake"), nullable=True),
        chk("notice", "closure", "(status = 'closed') = (closure_reason IS NOT NULL)"),
        enum(
            "notice", "received_via",
            ("courier", "process_server", "post", "email", "hand", "other"), nullable=True,
        ),
        enum("notice", "court_level", LEVELS, nullable=True),
        enum(
            "notice", "court_match_state",
            ("none", "queued", "waiting_refresh", "linked", "needs_confirmation",
             "left_unlinked", "unavailable"),
        ),
        enum(
            "notice", "court_match_method",
            ("cnr_verified", "case_number_match", "single_name_match", "confirmed_by_person"),
            nullable=True,
        ),
        enum("notice", "priority", PRIOS, nullable=True),
        enum("notice", "priority_set_by", ("person", "rule"), nullable=True),
        enum(
            "notice", "routed_via",
            ("rotation", "team_lead", "default_team", "default_team_lead", "none"), nullable=True,
        ),
        enum("notice", "acknowledged_channel", ("web", "api"), nullable=True),
        enum(
            "notice", "review_state",
            ("reading", "matching", "needs_review", "passed", "reviewed", "not_applicable"),
        ),
    )
    op.create_index(
        "uq_notice_org_source_message", "notice", ["org_id", "source_message_id"], unique=True,
        postgresql_where=sa.text("source_message_id IS NOT NULL"),
    )
    op.create_index("ix_notice_org_status", "notice", ["org_id", "status"])
    op.create_index("ix_notice_org_case_number", "notice", ["org_id", "case_number"])
    op.create_index("ix_notice_org_printed_cnr", "notice", ["org_id", "printed_cnr"])
    op.create_index("ix_notice_org_court_match_state", "notice", ["org_id", "court_match_state"])
    op.create_index("ix_notice_org_review_state", "notice", ["org_id", "review_state"])
    op.create_index(
        "ix_notice_ack_pending", "notice", ["org_id", "ack_due_at"],
        postgresql_where=sa.text("acknowledged_at IS NULL"),
    )

    create(
        "notice_document",
        *std(),
        fk("notice_id", "notice.id", ondelete="RESTRICT", nullable=False),
        fk("storage_object_id", "storage_object.id", ondelete="RESTRICT", nullable=False),
        sa.Column("filename", sa.String(500), nullable=False),
        sa.Column("mime_type", sa.String(255), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("text_status", sa.String(10), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("extracted_text", sa.Text()),
        sa.Column("extraction_method", sa.String(40)),
        sa.Column("extraction_quality", sa.Double()),
        flag("ocr_used", "false"),
        enum("notice_document", "role", ("original", "email_body", "attachment")),
        enum("notice_document", "text_status", ("pending", "done", "failed")),
    )
    op.create_index("ix_notice_document_org_sha", "notice_document", ["org_id", "sha256"])
    op.execute(
        "CREATE INDEX ix_notice_document_fts ON notice_document USING gin "
        "(to_tsvector('english', left(coalesce(extracted_text, ''), 200000)))"
    )

    create(
        "notice_event",
        *std(),
        fk("notice_id", "notice.id", ondelete="RESTRICT", nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        fk("actor_user_id", "user.id"),
        sa.Column("data", sa.JSON()),
    )
    op.create_index("ix_notice_event_notice_created", "notice_event", ["notice_id", "created_at"])

    create(
        "notice_deadline",
        *std(),
        fk("notice_id", "notice.id", ondelete="RESTRICT", nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("title", sa.String(300)),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("source_kind", sa.String(20), nullable=False),
        sa.Column("source_label", sa.String(500), nullable=False),
        sa.Column("source_quote", sa.Text()),
        sa.Column("formula", sa.Text()),
        sa.Column("facts", sa.JSON()),
        sa.Column("anchor_kind", sa.String(20)),
        sa.Column("anchor_date", sa.Date()),
        fk("court_case_id", "court_case.id", ondelete="SET NULL"),
        fk("court_order_id", "court_case_order.id", ondelete="SET NULL"),
        ts("provider_updated_at"),
        ts("fetched_at"),
        fk("entered_by_user_id", "user.id"),
        flag("needs_confirmation", "false"),
        fk("confirmed_by_user_id", "user.id"),
        ts("confirmed_at"),
        fk("superseded_by_id", "notice_deadline.id", ondelete="SET NULL"),
        ts("superseded_at"),
        ts("cancelled_at"),
        fk("cancelled_by_user_id", "user.id"),
        sa.Column("cancel_reason", sa.Text()),
        sa.Column("last_reminder_stage", sa.String(10)),
        ts("last_reminder_at"),
        enum("notice_deadline", "kind", ("notice", "hearing", "order", "person")),
        enum(
            "notice_deadline", "source_kind",
            ("notice_wording", "order_wording", "court_record", "person"),
        ),
        chk("notice_deadline", "label", "length(btrim(source_label)) > 0"),
        enum(
            "notice_deadline", "anchor_kind",
            ("notice_date", "receipt", "service", "order_date", "explicit"), nullable=True,
        ),
        enum(
            "notice_deadline", "last_reminder_stage", ("t7", "t3", "due", "overdue"), nullable=True
        ),
        chk(
            "notice_deadline", "confirmer",
            "source_kind NOT IN ('notice_wording','order_wording') "
            "OR needs_confirmation OR confirmed_by_user_id IS NOT NULL",
        ),
    )
    op.create_index(
        "ix_notice_deadline_active", "notice_deadline", ["org_id", "due_date"],
        postgresql_where=sa.text("superseded_at IS NULL AND cancelled_at IS NULL"),
    )

    create(
        "notice_court_fact",
        *std(actor=False),
        fk("notice_id", "notice.id", ondelete="RESTRICT", nullable=False),
        sa.Column("field", sa.String(30), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        fk("entered_by_user_id", "user.id", nullable=False),
        ts("entered_at", nullable=False),
        ts("replaced_at"),
        fk("replaced_by_run_id", "court_sync_run.id", ondelete="SET NULL"),
        enum(
            "notice_court_fact", "field", ("next_hearing_date", "status", "stage", "order")
        ),
    )
    op.create_index(
        "uq_notice_court_fact_active", "notice_court_fact", ["notice_id", "field"], unique=True,
        postgresql_where=sa.text("replaced_at IS NULL AND field <> 'order'"),
    )

    create(
        "court_case_candidate",
        *std(),
        sa.Column("purpose", sa.String(10), nullable=False),
        fk("notice_id", "notice.id", ondelete="RESTRICT"),
        fk("legal_entity_id", "legal_entity.id", ondelete="RESTRICT"),
        sa.Column("provider_case_id", sa.String(32), nullable=False),
        sa.Column("court_level", sa.String(10)),
        sa.Column("court_name", sa.String(300)),
        sa.Column("case_number", sa.String(120)),
        sa.Column("case_type", sa.String(120)),
        sa.Column("filing_year", sa.Integer()),
        sa.Column("filing_date", sa.Date()),
        jlist("parties"),
        sa.Column("matched_name", sa.String(300)),
        sa.Column("matched_party", sa.String(300)),
        flag("similar_name", "false"),
        sa.Column("status", sa.String(12), nullable=False, server_default=sa.text("'pending'")),
        fk("decided_by_user_id", "user.id"),
        ts("decided_at"),
        fk("created_notice_id", "notice.id", ondelete="SET NULL"),
        enum("court_case_candidate", "purpose", ("match", "discovery")),
        chk("court_case_candidate", "notice", "(purpose = 'match') = (notice_id IS NOT NULL)"),
        enum("court_case_candidate", "court_level", LEVELS, nullable=True),
        enum(
            "court_case_candidate", "status",
            ("pending", "linked", "accepted", "dismissed", "superseded"),
        ),
    )
    op.create_index(
        "ix_court_case_candidate_org_purpose_status", "court_case_candidate",
        ["org_id", "purpose", "status"],
    )
    op.create_index(
        "uq_candidate_discovery", "court_case_candidate", ["org_id", "provider_case_id"],
        unique=True, postgresql_where=sa.text("purpose = 'discovery'"),
    )
    op.create_index(
        "uq_candidate_match", "court_case_candidate", ["notice_id", "provider_case_id"],
        unique=True, postgresql_where=sa.text("purpose = 'match'"),
    )

    create(
        "court_provider_call",
        *std(actor=False),
        sa.Column("endpoint", sa.String(30), nullable=False),
        sa.Column("purpose", sa.String(20), nullable=False),
        fk("court_case_id", "court_case.id", ondelete="SET NULL"),
        fk("sync_run_id", "court_sync_run.id", ondelete="SET NULL"),
        fk("notice_id", "notice.id", ondelete="SET NULL"),
        num("units", "1"),
        sa.Column("http_status", sa.Integer()),
        sa.Column("error_code", sa.String(40)),
        sa.Column("billed", sa.Boolean(), nullable=False),
        sa.Column("cost_inr", sa.Numeric(12, 4), nullable=False, server_default=sa.text("0")),
        ts("called_at", nullable=False),
        enum(
            "court_provider_call", "endpoint",
            ("case", "refresh", "bulk_refresh", "bulk_refresh_status", "search", "order", "refund"),
        ),
        enum(
            "court_provider_call", "purpose",
            ("match", "schedule", "manual", "final_check", "link", "discovery", "order_text",
             "provider_check"),
        ),
    )
    op.create_index(
        "ix_court_provider_call_org_called", "court_provider_call", ["org_id", "called_at"]
    )

    op.add_column(
        "legal_entity",
        sa.Column("aliases", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "intake_team_member",
        sa.Column("is_lead", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index(
        "uq_intake_team_member_lead", "intake_team_member", ["team_id"], unique=True,
        postgresql_where=sa.text("is_lead"),
    )


def downgrade() -> None:
    op.drop_index("uq_intake_team_member_lead", table_name="intake_team_member")
    op.drop_column("intake_team_member", "is_lead")
    op.drop_column("legal_entity", "aliases")
    for table in (
        "court_provider_call", "court_case_candidate", "notice_court_fact", "notice_deadline",
        "notice_event", "notice_document", "notice", "court_case_change", "court_case_order",
        "court_sync_run", "court_case", "notice_routing_rule", "notice_category",
    ):
        op.drop_table(table)

    # The three old notice tables as they stood at 0083 (0032+0033+0034+0035+0072), empty.
    op.execute(
        """
        CREATE TABLE notice (
            id                  VARCHAR(36)  PRIMARY KEY,
            org_id              VARCHAR(36)  NOT NULL,
            ref                 VARCHAR(20)  NOT NULL,
            direction           VARCHAR(10)  NOT NULL DEFAULT 'received',
            notice_type         VARCHAR(40)  NOT NULL DEFAULT 'other',
            subject             VARCHAR(200) NOT NULL,
            description         TEXT         NOT NULL DEFAULT '',
            counterparty_name   VARCHAR(200) NOT NULL,
            counterparty_ref    VARCHAR(120),
            contract_id         VARCHAR(36) REFERENCES contract(id) ON DELETE SET NULL,
            notice_date         DATE,
            received_at         DATE,
            response_due_date   DATE,
            status              VARCHAR(20)  NOT NULL DEFAULT 'open',
            priority            VARCHAR(20)  NOT NULL DEFAULT 'Medium',
            owner_user_id       VARCHAR(36) REFERENCES "user"(id),
            responded_at        TIMESTAMPTZ,
            response_summary    TEXT,
            closed_at           TIMESTAMPTZ,
            created_by_user_id  VARCHAR(36),
            updated_by_user_id  VARCHAR(36),
            created_at          TIMESTAMPTZ  NOT NULL DEFAULT now(),
            updated_at          TIMESTAMPTZ  NOT NULL DEFAULT now(),
            last_reminder_stage VARCHAR(10),
            last_reminder_at    TIMESTAMPTZ,
            draft_response      TEXT,
            draft_response_at   TIMESTAMPTZ,
            escalated_intake_request_id VARCHAR(36)
                REFERENCES intake_request(id) ON DELETE SET NULL,
            deadline_basis      JSON
        )
        """
    )
    op.execute("CREATE INDEX ix_notice_org_id ON notice (org_id)")
    op.execute("CREATE INDEX ix_notice_org_status_due ON notice (org_id, status, response_due_date)")
    op.execute("CREATE INDEX ix_notice_contract_id ON notice (contract_id)")
    op.execute("CREATE INDEX ix_notice_owner_user_id ON notice (owner_user_id)")
    op.execute("CREATE UNIQUE INDEX uq_notice_org_ref ON notice (org_id, ref)")
    op.execute(
        "CREATE INDEX ix_notice_escalated_intake_request_id "
        "ON notice (escalated_intake_request_id)"
    )
    op.execute(
        """
        CREATE TABLE notice_event (
            id                  VARCHAR(36)  PRIMARY KEY,
            org_id              VARCHAR(36)  NOT NULL,
            notice_id           VARCHAR(36)  NOT NULL REFERENCES notice(id) ON DELETE CASCADE,
            kind                VARCHAR(30)  NOT NULL,
            body                TEXT,
            actor_user_id       VARCHAR(36),
            created_by_user_id  VARCHAR(36),
            updated_by_user_id  VARCHAR(36),
            created_at          TIMESTAMPTZ  NOT NULL DEFAULT now(),
            updated_at          TIMESTAMPTZ  NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_notice_event_org_id ON notice_event (org_id)")
    op.execute(
        "CREATE INDEX ix_notice_event_notice_id_created ON notice_event (notice_id, created_at)"
    )
    op.execute(
        """
        CREATE TABLE notice_document (
            id                  VARCHAR(36)  PRIMARY KEY,
            org_id              VARCHAR(36)  NOT NULL,
            notice_id           VARCHAR(36)  NOT NULL REFERENCES notice(id) ON DELETE CASCADE,
            filename            VARCHAR(300) NOT NULL,
            mime_type           VARCHAR(120) NOT NULL,
            size_bytes          INTEGER      NOT NULL DEFAULT 0,
            extracted_text      TEXT,
            extraction_quality  DOUBLE PRECISION,
            created_by_user_id  VARCHAR(36),
            updated_by_user_id  VARCHAR(36),
            created_at          TIMESTAMPTZ  NOT NULL DEFAULT now(),
            updated_at          TIMESTAMPTZ  NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_notice_document_org_id ON notice_document (org_id)")
    op.execute("CREATE INDEX ix_notice_document_notice_id ON notice_document (notice_id)")
