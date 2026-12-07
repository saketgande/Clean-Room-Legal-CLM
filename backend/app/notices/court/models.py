"""Court-record cache, sync runs, change log, match candidates and provider spend
ledger (spec 018). `court_case` is the last good record from the provider; a
failed check never overwrites it."""

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import (
    text as sql_text,
)

from app.core.database import (
    ActorTrackedMixin,
    Base,
    IdMixin,
    OrgScopedMixin,
    TableNameMixin,
    TimestampMixin,
)
from app.notices.models import COURT_LEVELS, _chk, _fk, _in, _json_list


def _now() -> datetime:
    return datetime.now(UTC)


SYNC_STATES = ("not_verified", "ok", "stale", "failing")
CHECK_FREQUENCIES = ("daily", "weekly", "stopped")
STOPPED_REASONS = ("disposed", "no_open_notices")
ORDER_KINDS = ("interim", "judgment")
ORDER_TEXT_STATES = ("pending", "fetched", "unavailable", "skipped")
ORDER_DEADLINE_STATES = ("pending", "read", "none_found", "failed", "no_text", "skipped")
RUN_TRIGGERS = ("schedule", "manual", "match", "final_check", "link")
RUN_STATUSES = ("queued", "refreshing", "reading", "done", "failed")
RUN_RESULTS = ("updated", "unchanged", "failed")
CHANGE_SOURCES = ("court_record", "person")
ALERT_KINDS = ("hearing", "order", "status", "stage")
CANDIDATE_PURPOSES = ("match", "discovery")
CANDIDATE_STATUSES = ("pending", "linked", "confirmed", "rejected", "superseded")
IDENTIFICATIONS = ("identified", "needs_review", "unlikely")
AI_LEANINGS = ("ours", "not_ours", "unsure")
DECIDED_BY = ("auto", "person")
CALL_ENDPOINTS = (
    "case", "refresh", "bulk_refresh", "bulk_refresh_status", "search", "order", "refund",
)  # fmt: skip
CALL_PURPOSES = (
    "match", "schedule", "manual", "final_check", "link", "discovery", "order_text",
    "order_document", "provider_check",
)  # fmt: skip


class CourtCase(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    provider = Column(String(30), nullable=False, default="ecourtsindia", server_default=sql_text("'ecourtsindia'"))
    provider_case_id = Column(String(32), nullable=False)
    is_official_cnr = Column(Boolean, nullable=False)
    court_level = Column(String(10), nullable=True)
    court_name = Column(String(300), nullable=True)
    court_code = Column(String(60), nullable=True)
    case_number = Column(String(120), nullable=True)
    case_type = Column(String(120), nullable=True)
    filing_year = Column(Integer, nullable=True)
    filing_date = Column(Date, nullable=True)
    title = Column(String(500), nullable=True)
    status = Column(String(200), nullable=True)
    stage = Column(String(200), nullable=True)
    disposal_type = Column(String(200), nullable=True)
    next_hearing_date = Column(Date, nullable=True)
    last_hearing_date = Column(Date, nullable=True)
    decision_date = Column(Date, nullable=True)
    judges = _json_list()
    parties = _json_list()
    advocates = _json_list()
    court_number = Column(String(60), nullable=True)
    record = Column(JSON, nullable=True)
    provider_updated_at = Column(DateTime(timezone=True), nullable=True)
    last_checked_at = Column(DateTime(timezone=True), nullable=True)
    last_success_at = Column(DateTime(timezone=True), nullable=True)
    sync_state = Column(String(20), nullable=False, default="not_verified", server_default=sql_text("'not_verified'"))
    consecutive_failures = Column(Integer, nullable=False, default=0, server_default=sql_text("0"))
    last_error_code = Column(String(40), nullable=True)
    check_frequency = Column(String(10), nullable=False, default="daily", server_default=sql_text("'daily'"))
    disposed_on = Column(Date, nullable=True)
    final_checks_done = Column(Integer, nullable=False, default=0, server_default=sql_text("0"))
    stopped_reason = Column(String(40), nullable=True)

    __table_args__ = (
        UniqueConstraint("org_id", "provider", "provider_case_id", name="uq_court_case_org_provider_id"),
        _chk("court_level", COURT_LEVELS),
        CheckConstraint(_in("sync_state", SYNC_STATES), name="sync_state"),
        CheckConstraint(_in("check_frequency", CHECK_FREQUENCIES), name="check_frequency"),
        CheckConstraint("final_checks_done BETWEEN 0 AND 2", name="final_checks"),
        _chk("stopped_reason", STOPPED_REASONS),
        Index("ix_court_case_org_next_hearing", "org_id", "next_hearing_date"),
        Index("ix_court_case_org_sync_state", "org_id", "sync_state"),
    )


class CourtSyncRun(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    court_case_id = _fk("court_case.id", ondelete="RESTRICT", nullable=False)
    trigger = Column(String(15), nullable=False)
    status = Column(String(12), nullable=False)
    result = Column(String(10), nullable=True)
    error_code = Column(String(40), nullable=True)
    error_message = Column(Text, nullable=True)
    requested_by_user_id = _fk("user.id")
    queued_at = Column(DateTime(timezone=True), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    refresh_requested_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    cost_inr = Column(Numeric(12, 4), nullable=False, default=0, server_default=sql_text("0"))
    fields_changed = _json_list()
    refetch_requested = Column(Boolean, nullable=False, default=False, server_default=sql_text("false"))

    __table_args__ = (
        CheckConstraint(_in("trigger", RUN_TRIGGERS), name="trigger"),
        CheckConstraint(_in("status", RUN_STATUSES), name="status"),
        _chk("result", RUN_RESULTS),
        Index("ix_court_sync_run_case_queued", "court_case_id", "queued_at"),
        Index(
            "ix_court_sync_run_manual", "requested_by_user_id", "queued_at",
            postgresql_where=sql_text("trigger = 'manual'"),
        ),
        Index(
            "uq_court_sync_run_active", "court_case_id", unique=True,
            postgresql_where=sql_text("status IN ('queued','refreshing','reading')"),
        ),
    )


class CourtCaseOrder(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    court_case_id = _fk("court_case.id", ondelete="RESTRICT", nullable=False)
    provider_order_ref = Column(String(200), nullable=False)
    kind = Column(String(10), nullable=False)
    order_date = Column(Date, nullable=True)
    description = Column(Text, nullable=True)
    first_seen_run_id = _fk("court_sync_run.id", ondelete="SET NULL")
    # Orders present when the case was first linked: no fetch, no alert.
    baseline = Column(Boolean, nullable=False, default=False, server_default=sql_text("false"))
    text_state = Column(String(12), nullable=False, default="pending", server_default=sql_text("'pending'"))
    text = Column(Text, nullable=True)
    text_fetched_at = Column(DateTime(timezone=True), nullable=True)
    storage_object_id = _fk("storage_object.id", ondelete="SET NULL")  # the order's real PDF
    retrieved_at = Column(DateTime(timezone=True), nullable=True)  # when the PDF/text was downloaded
    deadline_state = Column(String(12), nullable=False, default="pending", server_default=sql_text("'pending'"))

    @property
    def has_file(self) -> bool:
        return self.storage_object_id is not None

    __table_args__ = (
        UniqueConstraint("court_case_id", "provider_order_ref", name="uq_court_case_order_ref"),
        CheckConstraint(_in("kind", ORDER_KINDS), name="kind"),
        CheckConstraint(_in("text_state", ORDER_TEXT_STATES), name="text_state"),
        CheckConstraint(_in("deadline_state", ORDER_DEADLINE_STATES), name="deadline_state"),
    )


class CourtCaseChange(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    court_case_id = _fk("court_case.id", ondelete="RESTRICT", nullable=False)
    sync_run_id = _fk("court_sync_run.id", ondelete="SET NULL")
    field = Column(String(80), nullable=False)
    old_value = Column(JSON, nullable=True)
    new_value = Column(JSON, nullable=True)
    source = Column(String(15), nullable=False)
    changed_by_user_id = _fk("user.id")
    provider_updated_at = Column(DateTime(timezone=True), nullable=True)
    fetched_at = Column(DateTime(timezone=True), nullable=False)
    alert_kind = Column(String(20), nullable=True)
    alerted_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by_user_id = _fk("user.id")
    review_note = Column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(_in("source", CHANGE_SOURCES), name="source"),
        _chk("alert_kind", ALERT_KINDS),
        Index("ix_court_case_change_case_created", "court_case_id", "created_at"),
        Index(
            "ix_court_case_change_unreviewed", "court_case_id",
            postgresql_where=sql_text(
                "alert_kind IN ('order', 'status', 'stage') AND reviewed_at IS NULL"
            ),
        ),
    )


class CourtCaseCandidate(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    purpose = Column(String(10), nullable=False)
    notice_id = _fk("notice.id", ondelete="RESTRICT")
    legal_entity_id = _fk("legal_entity.id", ondelete="RESTRICT")
    provider_case_id = Column(String(32), nullable=False)
    court_level = Column(String(10), nullable=True)
    court_name = Column(String(300), nullable=True)
    case_number = Column(String(120), nullable=True)
    case_type = Column(String(120), nullable=True)
    filing_year = Column(Integer, nullable=True)
    filing_date = Column(Date, nullable=True)
    parties = _json_list()
    matched_name = Column(String(300), nullable=True)
    matched_party = Column(String(300), nullable=True)
    similar_name = Column(Boolean, nullable=False, default=False, server_default=sql_text("false"))
    status = Column(String(12), nullable=False, default="pending", server_default=sql_text("'pending'"))
    decided_by_user_id = _fk("user.id")
    decided_at = Column(DateTime(timezone=True), nullable=True)
    created_notice_id = _fk("notice.id", ondelete="SET NULL")
    # Scored identification (A3 D2): rules score, the AI only explains the middle band.
    score = Column(Numeric(3, 2), nullable=True)
    identification = Column(String(12), nullable=True)
    evidence = _json_list()
    uncertainties = _json_list()
    missing = _json_list()
    matched_aliases = _json_list()
    our_role = Column(String(40), nullable=True)
    case_status = Column(String(200), nullable=True)
    registration_date = Column(Date, nullable=True)
    next_hearing_date = Column(Date, nullable=True)
    decision_date = Column(Date, nullable=True)
    retrieved_at = Column(DateTime(timezone=True), nullable=False, default=_now, server_default=sql_text("now()"))
    ai_leaning = Column(String(10), nullable=True)
    ai_explanation = Column(Text, nullable=True)
    ai_call_id = Column(String(36), nullable=True)
    decided_by = Column(String(6), nullable=True)
    decision_reason = Column(String(500), nullable=True)

    __table_args__ = (
        CheckConstraint("score IS NULL OR score BETWEEN 0 AND 1", name="score"),
        _chk("identification", IDENTIFICATIONS),
        _chk("ai_leaning", AI_LEANINGS),
        _chk("decided_by", DECIDED_BY),
        Index("ix_court_case_candidate_org_entity_status", "org_id", "legal_entity_id", "status"),
        CheckConstraint(_in("purpose", CANDIDATE_PURPOSES), name="purpose"),
        CheckConstraint("(purpose = 'match') = (notice_id IS NOT NULL)", name="notice"),
        _chk("court_level", COURT_LEVELS),
        CheckConstraint(_in("status", CANDIDATE_STATUSES), name="status"),
        Index("ix_court_case_candidate_org_purpose_status", "org_id", "purpose", "status"),
        # A dismissed discovery can never be inserted again (FR-092).
        Index(
            "uq_candidate_discovery", "org_id", "provider_case_id", unique=True,
            postgresql_where=sql_text("purpose = 'discovery'"),
        ),
        Index(
            "uq_candidate_match", "notice_id", "provider_case_id", unique=True,
            postgresql_where=sql_text("purpose = 'match'"),
        ),
    )


class CourtProviderCall(TableNameMixin, IdMixin, OrgScopedMixin, TimestampMixin, Base):
    """Spend ledger and rate counter: one row per provider call (negative cost on refund)."""

    endpoint = Column(String(30), nullable=False)
    purpose = Column(String(20), nullable=False)
    court_case_id = _fk("court_case.id", ondelete="SET NULL")
    sync_run_id = _fk("court_sync_run.id", ondelete="SET NULL")
    notice_id = _fk("notice.id", ondelete="SET NULL")
    legal_entity_id = _fk("legal_entity.id", ondelete="SET NULL")
    units = Column(Integer, nullable=False, default=1, server_default=sql_text("1"))
    http_status = Column(Integer, nullable=True)
    error_code = Column(String(40), nullable=True)
    billed = Column(Boolean, nullable=False)
    cost_inr = Column(Numeric(12, 4), nullable=False, default=0, server_default=sql_text("0"))
    called_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        CheckConstraint(_in("endpoint", CALL_ENDPOINTS), name="endpoint"),
        CheckConstraint(_in("purpose", CALL_PURPOSES), name="purpose"),
        Index("ix_court_provider_call_org_called", "org_id", "called_at"),
    )
