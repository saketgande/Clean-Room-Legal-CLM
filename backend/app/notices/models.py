"""Legal-notice register (spec 018).

A Notice is a tracked legal communication, received or sent. Deadlines live in
`notice_deadline` (one row per due date, each with its source), never as a bare
date on the notice. Court facts come from `court_case` (app/notices/court).
Enum-ish fields are validated VARCHARs with named CHECKs, never DB enums, so
adding a value is a code change plus a small migration, same as the intake models.
"""

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Sequence,
    String,
    Text,
    UniqueConstraint,
    text,
)

from app.core.database import (
    ActorTrackedMixin,
    Base,
    IdMixin,
    OrgScopedMixin,
    SoftDeleteMixin,
    TableNameMixin,
    TimestampMixin,
)

DIRECTIONS = ("received", "sent")
RAISED_BY = ("us", "them")
RAISED_BY_SOURCES = ("auto", "person")
SOURCES = ("upload", "email", "discovery", "outgoing")
STATUSES = ("draft", "open", "acknowledged", "responded", "escalated", "closed")
CLOSURE_REASONS = ("closed", "not_ours", "moved_to_intake", "decided")
RECEIVED_VIA = ("courier", "process_server", "post", "email", "hand", "other")
COURT_LEVELS = ("SC", "HC", "DC", "TRIBUNAL")
COURT_MATCH_STATES = (
    "none", "queued", "waiting_refresh", "linked", "needs_confirmation",
    "left_unlinked", "unavailable",
)  # fmt: skip
COURT_MATCH_METHODS = (
    "cnr_verified", "case_number_match", "single_name_match", "confirmed_by_person",
    "auto_identified",
)  # fmt: skip
PRIORITIES = ("Critical", "High", "Medium", "Low")
PRIORITY_SET_BY = ("person", "rule")
ROUTED_VIA = ("rotation", "team_lead", "default_team", "default_team_lead", "none")
ACK_CHANNELS = ("web", "api")
REVIEW_STATES = ("reading", "matching", "needs_review", "passed", "reviewed", "not_applicable")
DOCUMENT_ROLES = ("original", "email_body", "attachment")
TEXT_STATUSES = ("pending", "done", "failed")
DOCUMENT_DATE_SOURCES = ("reading", "person")
DEADLINE_KINDS = ("notice", "hearing", "order", "person")
DEADLINE_SOURCE_KINDS = ("notice_wording", "order_wording", "court_record", "person")
DEADLINE_ANCHOR_KINDS = ("notice_date", "receipt", "service", "order_date", "explicit")
REMINDER_STAGES = ("t7", "t3", "due", "overdue")
REMINDER_STAGE_RANK = {None: 0, "": 0, "t7": 1, "t3": 2, "due": 3, "overdue": 4}
RISKS = ("high", "medium", "low")
DEPARTMENT_SOURCES = ("ai", "user")
HEARING_SOURCES = ("court", "person")
HEARING_OUTCOMES = (
    "adjourned", "part_heard", "reserved", "not_reached", "order_passed", "decided", "moved", "other",
)  # fmt: skip
RULING_RESULTS = ("in_favour", "against", "partly", "neutral")
RUN_TRIGGERS = ("hearing_upcoming", "order_direction", "ruling_against", "settlement_offer")
RUN_STATUSES = ("open", "done", "cancelled")
COURT_FACT_FIELDS = ("next_hearing_date", "status", "stage", "order")


# Declared on the metadata so create_all (the exam DB) builds it; migration 0032
# created the same sequence for real databases and 0084 keeps it.
NOTICE_REF_SEQ = Sequence("notice_ref_seq", start=1001, metadata=Base.metadata)


def _in(col: str, values) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def _chk(col: str, values, name: str | None = None) -> CheckConstraint:
    # Naming convention prefixes ck_<table>_, so `name` is the short part.
    return CheckConstraint(
        f"{col} IS NULL OR {_in(col, values)}", name=name or col
    )


def _fk(target: str, *, ondelete: str | None = None, nullable: bool = True):
    return Column(String(36), ForeignKey(target, ondelete=ondelete), nullable=nullable, index=True)


def _json_list():
    return Column(JSON, nullable=False, server_default=text("'[]'"))


class NoticeCategory(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    key = Column(String(60), nullable=False)
    name = Column(String(120), nullable=False)
    description = Column(String(500), nullable=True)
    active = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    sort_order = Column(Integer, nullable=False, default=100, server_default=text("100"))

    __table_args__ = (
        UniqueConstraint("org_id", "key", name="uq_notice_category_org_key"),
        Index("uq_notice_category_org_name", "org_id", text("lower(name)"), unique=True),
    )


class NoticeRoutingRule(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    name = Column(String(120), nullable=False)
    cond_category_id = _fk("notice_category.id", ondelete="RESTRICT")
    cond_legal_entity_id = _fk("legal_entity.id", ondelete="RESTRICT")
    cond_court_level = Column(String(10), nullable=True)
    cond_priority = Column(String(20), nullable=True)
    team_id = _fk("intake_team.id", ondelete="RESTRICT", nullable=False)
    ack_limit_minutes = Column(Integer, nullable=False)
    priority = Column(String(20), nullable=False)
    sort_order = Column(Integer, nullable=False, default=100, server_default=text("100"))
    active = Column(Boolean, nullable=False, default=True, server_default=text("true"))

    __table_args__ = (
        _chk("cond_court_level", COURT_LEVELS),
        _chk("cond_priority", PRIORITIES),
        CheckConstraint("ack_limit_minutes BETWEEN 15 AND 43200", name="ack_limit"),
        CheckConstraint(_in("priority", PRIORITIES), name="priority"),
        Index("ix_notice_routing_rule_org_active_sort", "org_id", "active", "sort_order"),
    )


class Notice(
    TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, SoftDeleteMixin, TimestampMixin, Base
):
    ref = Column(
        String(20), nullable=False, server_default=text("'NOT-' || nextval('notice_ref_seq')")
    )
    direction = Column(String(10), nullable=False)
    # Who started the case (A2.2): decided by code, a person's choice sticks.
    raised_by = Column(String(4), nullable=False, default="them", server_default=text("'them'"))
    raised_by_source = Column(
        String(6), nullable=False, default="auto", server_default=text("'auto'")
    )
    raised_by_reason = Column(String(300), nullable=True)
    source = Column(String(20), nullable=False)
    source_message_id = Column(String(255), nullable=True)
    status = Column(String(20), nullable=False, default="open", server_default=text("'open'"))
    closure_reason = Column(String(20), nullable=True)
    closure_note = Column(Text, nullable=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    closed_by_user_id = _fk("user.id")
    received_via = Column(String(20), nullable=True)
    received_on = Column(Date, nullable=True)
    served_on = Column(Date, nullable=True)
    notice_date = Column(Date, nullable=True)
    subject = Column(String(300), nullable=True)
    summary = Column(Text, nullable=True)
    counterparty_name = Column(String(300), nullable=True)
    category_id = _fk("notice_category.id", ondelete="RESTRICT")
    legal_entity_id = _fk("legal_entity.id", ondelete="RESTRICT")
    court_name = Column(String(300), nullable=True)
    court_level = Column(String(10), nullable=True)
    case_number = Column(String(120), nullable=True)
    case_type = Column(String(120), nullable=True)
    case_year = Column(Integer, nullable=True)
    printed_cnr = Column(String(32), nullable=True)
    parties = _json_list()
    court_case_id = _fk("court_case.id", ondelete="SET NULL")
    court_match_state = Column(
        String(20), nullable=False, default="none", server_default=text("'none'")
    )
    court_match_method = Column(String(30), nullable=True)
    court_match_reason = Column(Text, nullable=True)
    court_match_queued_at = Column(DateTime(timezone=True), nullable=True)
    court_match_attempts = Column(Integer, nullable=False, default=0, server_default=text("0"))
    court_linked_by_user_id = _fk("user.id")
    court_linked_at = Column(DateTime(timezone=True), nullable=True)
    priority = Column(String(20), nullable=True)
    priority_set_by = Column(String(10), nullable=True)
    team_id = _fk("intake_team.id", ondelete="SET NULL")
    owner_user_id = _fk("user.id")
    routing_rule_id = _fk("notice_routing_rule.id", ondelete="SET NULL")
    routed_via = Column(String(20), nullable=True)
    routed_at = Column(DateTime(timezone=True), nullable=True)
    ack_limit_minutes = Column(Integer, nullable=True)
    ack_due_at = Column(DateTime(timezone=True), nullable=True)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    acknowledged_by_user_id = _fk("user.id")
    acknowledged_channel = Column(String(10), nullable=True)
    ack_reminded_at = Column(DateTime(timezone=True), nullable=True)
    ack_escalated_at = Column(DateTime(timezone=True), nullable=True)
    review_state = Column(String(20), nullable=False)
    failed_checks = _json_list()
    review_reason = Column(Text, nullable=True)
    reviewed_by_user_id = _fk("user.id")
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    reading = Column(JSON, nullable=True)
    deadline_facts = Column(JSON, nullable=True)
    draft_reply = Column(Text, nullable=True)
    draft_reply_at = Column(DateTime(timezone=True), nullable=True)
    draft_reply_generated = Column(Boolean, nullable=True)
    response_summary = Column(Text, nullable=True)
    responded_on = Column(Date, nullable=True)
    responded_at = Column(DateTime(timezone=True), nullable=True)
    responded_by_user_id = _fk("user.id")
    intake_request_id = _fk("intake_request.id", ondelete="SET NULL")
    possible_duplicate_of_id = _fk("notice.id", ondelete="SET NULL")
    # Pinned copy of the notice's workflow steps (A2.3), like workflow_run.steps.
    workflow_id = _fk("workflow.id", ondelete="SET NULL")
    workflow_name = Column(String(160), nullable=True)
    workflow_steps = Column(JSON, nullable=True)
    # A paper notice merged into the case's one case file (A3 D1); the row is soft-deleted.
    merged_into_id = _fk("notice.id", ondelete="SET NULL")
    department = Column(String(60), nullable=True)
    department_source = Column(String(6), nullable=True)
    risk = Column(String(6), nullable=True)
    our_counsel = Column(String(300), nullable=True)
    business_contact_user_id = _fk("user.id")

    __table_args__ = (
        UniqueConstraint("org_id", "ref", name="uq_notice_org_ref"),
        _chk("department_source", DEPARTMENT_SOURCES),
        _chk("risk", RISKS),
        Index("ix_notice_org_department", "org_id", "department"),
        Index("ix_notice_org_risk", "org_id", "risk"),
        # One case file per court case (A3 D1).
        Index(
            "uq_notice_org_court_case", "org_id", "court_case_id", unique=True,
            postgresql_where=text("court_case_id IS NOT NULL AND deleted_at IS NULL"),
        ),
        Index(
            "uq_notice_org_source_message", "org_id", "source_message_id", unique=True,
            postgresql_where=text("source_message_id IS NOT NULL"),
        ),
        CheckConstraint(_in("direction", DIRECTIONS), name="direction"),
        CheckConstraint(_in("raised_by", RAISED_BY), name="raised_by"),
        CheckConstraint(_in("raised_by_source", RAISED_BY_SOURCES), name="raised_by_source"),
        CheckConstraint(_in("source", SOURCES), name="source"),
        CheckConstraint(_in("status", STATUSES), name="status"),
        _chk("closure_reason", CLOSURE_REASONS),
        CheckConstraint("(status = 'closed') = (closure_reason IS NOT NULL)", name="closure"),
        _chk("received_via", RECEIVED_VIA),
        _chk("court_level", COURT_LEVELS),
        CheckConstraint(_in("court_match_state", COURT_MATCH_STATES), name="court_match_state"),
        _chk("court_match_method", COURT_MATCH_METHODS),
        _chk("priority", PRIORITIES),
        _chk("priority_set_by", PRIORITY_SET_BY),
        _chk("routed_via", ROUTED_VIA),
        _chk("acknowledged_channel", ACK_CHANNELS),
        CheckConstraint(_in("review_state", REVIEW_STATES), name="review_state"),
        Index("ix_notice_org_status", "org_id", "status"),
        Index("ix_notice_org_raised_by", "org_id", "raised_by"),
        Index("ix_notice_org_case_number", "org_id", "case_number"),
        Index("ix_notice_org_printed_cnr", "org_id", "printed_cnr"),
        Index("ix_notice_org_court_match_state", "org_id", "court_match_state"),
        Index("ix_notice_org_review_state", "org_id", "review_state"),
        Index(
            "ix_notice_ack_pending", "org_id", "ack_due_at",
            postgresql_where=text("acknowledged_at IS NULL"),
        ),
    )


class NoticeDocument(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    notice_id = _fk("notice.id", ondelete="RESTRICT", nullable=False)
    storage_object_id = _fk("storage_object.id", ondelete="RESTRICT", nullable=False)
    filename = Column(String(500), nullable=False)
    mime_type = Column(String(255), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    role = Column(String(20), nullable=False)
    text_status = Column(String(10), nullable=False, default="pending", server_default=text("'pending'"))
    extracted_text = Column(Text, nullable=True)
    extraction_method = Column(String(40), nullable=True)
    extraction_quality = Column(Double, nullable=True)
    # {"1": {"start": 0, "end": 812}, ...}: page -> offsets into extracted_text. NULL on old rows.
    page_map = Column(JSON, nullable=True)
    ocr_used = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    document_date = Column(Date, nullable=True)
    document_date_source = Column(String(10), nullable=True)

    __table_args__ = (
        _chk("document_date_source", DOCUMENT_DATE_SOURCES),
        CheckConstraint(_in("role", DOCUMENT_ROLES), name="role"),
        CheckConstraint(_in("text_status", TEXT_STATUSES), name="text_status"),
        Index("ix_notice_document_org_sha", "org_id", "sha256"),
        Index(
            "ix_notice_document_fts",
            text("to_tsvector('english', left(coalesce(extracted_text, ''), 200000))"),
            postgresql_using="gin",
        ),
    )


class NoticeEvent(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    """Append-only timeline entry; a correction is a new event."""

    notice_id = _fk("notice.id", ondelete="RESTRICT", nullable=False)
    kind = Column(String(40), nullable=False)
    body = Column(Text, nullable=False)
    actor_user_id = _fk("user.id")  # NULL = system
    data = Column(JSON, nullable=True)

    __table_args__ = (Index("ix_notice_event_notice_created", "notice_id", "created_at"),)


class NoticeDeadline(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    notice_id = _fk("notice.id", ondelete="RESTRICT", nullable=False)
    kind = Column(String(10), nullable=False)
    title = Column(String(300), nullable=True)
    due_date = Column(Date, nullable=False)
    source_kind = Column(String(20), nullable=False)
    source_label = Column(String(500), nullable=False)
    source_quote = Column(Text, nullable=True)
    formula = Column(Text, nullable=True)
    facts = Column(JSON, nullable=True)
    anchor_kind = Column(String(20), nullable=True)
    anchor_date = Column(Date, nullable=True)
    court_case_id = _fk("court_case.id", ondelete="SET NULL")
    court_order_id = _fk("court_case_order.id", ondelete="SET NULL")
    provider_updated_at = Column(DateTime(timezone=True), nullable=True)
    fetched_at = Column(DateTime(timezone=True), nullable=True)
    entered_by_user_id = _fk("user.id")
    needs_confirmation = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    confirmed_by_user_id = _fk("user.id")
    confirmed_at = Column(DateTime(timezone=True), nullable=True)
    superseded_by_id = _fk("notice_deadline.id", ondelete="SET NULL")
    superseded_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_by_user_id = _fk("user.id")
    cancel_reason = Column(Text, nullable=True)
    last_reminder_stage = Column(String(10), nullable=True)
    last_reminder_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("kind", DEADLINE_KINDS), name="kind"),
        CheckConstraint(_in("source_kind", DEADLINE_SOURCE_KINDS), name="source_kind"),
        CheckConstraint("length(btrim(source_label)) > 0", name="label"),
        _chk("anchor_kind", DEADLINE_ANCHOR_KINDS),
        _chk("last_reminder_stage", REMINDER_STAGES),
        CheckConstraint(
            "source_kind NOT IN ('notice_wording','order_wording') "
            "OR needs_confirmation OR confirmed_by_user_id IS NOT NULL",
            name="confirmer",
        ),
        Index(
            "ix_notice_deadline_active", "org_id", "due_date",
            postgresql_where=text("superseded_at IS NULL AND cancelled_at IS NULL"),
        ),
    )


class NoticeHearing(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    """One row per (notice, hearing date), tracked from the day the case file is opened (A5.5)."""

    notice_id = _fk("notice.id", ondelete="RESTRICT", nullable=False)
    court_case_id = _fk("court_case.id", ondelete="SET NULL")
    hearing_date = Column(Date, nullable=False)
    source = Column(String(10), nullable=False)
    purpose = Column(String(300), nullable=True)
    outcome = Column(String(20), nullable=True)
    result = Column(String(10), nullable=True)
    next_date = Column(Date, nullable=True)
    note = Column(Text, nullable=True)
    recorded_by_user_id = _fk("user.id")
    recorded_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("source", HEARING_SOURCES), name="source"),
        _chk("outcome", HEARING_OUTCOMES),
        _chk("result", RULING_RESULTS),
        CheckConstraint(
            "result IS NULL OR outcome IN ('order_passed', 'decided')", name="result_outcome"
        ),
        UniqueConstraint("notice_id", "hearing_date", name="uq_notice_hearing_notice_date"),
        Index("ix_notice_hearing_org_date", "org_id", "hearing_date"),
        Index(
            "ix_notice_hearing_open", "org_id", "hearing_date",
            postgresql_where=text("outcome IS NULL"),
        ),
    )


class NoticeRun(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    """A notice workflow started by an event other than opening (A5.13); fires once per event."""

    notice_id = _fk("notice.id", ondelete="RESTRICT", nullable=False)
    workflow_id = _fk("workflow.id", ondelete="SET NULL")
    workflow_name = Column(String(160), nullable=True)
    trigger = Column(String(20), nullable=False)
    trigger_ref = Column(String(36), nullable=True)
    anchor_date = Column(Date, nullable=True)
    steps = Column(JSON, nullable=False)
    status = Column(String(10), nullable=False, server_default="open")
    closed_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("trigger", RUN_TRIGGERS), name="trigger"),
        CheckConstraint(_in("status", RUN_STATUSES), name="status"),
        UniqueConstraint("notice_id", "trigger", "trigger_ref", name="uq_notice_run_event"),
        Index("ix_notice_run_org_status", "org_id", "status"),
    )


class NoticeDepartmentViewer(TableNameMixin, IdMixin, OrgScopedMixin, ActorTrackedMixin, TimestampMixin, Base):
    """Names a user who may read (not act on) every notice of one department (A5.17)."""

    user_id = _fk("user.id", ondelete="CASCADE", nullable=False)
    department = Column(String(60), nullable=False)

    __table_args__ = (UniqueConstraint("org_id", "user_id", "department", name="uq_notice_dept_viewer"),)


class NoticeCourtFact(TableNameMixin, IdMixin, OrgScopedMixin, TimestampMixin, Base):
    """A court fact a person typed in while the court record was unavailable."""

    notice_id = _fk("notice.id", ondelete="RESTRICT", nullable=False)
    field = Column(String(30), nullable=False)
    value = Column(JSON, nullable=False)
    entered_by_user_id = _fk("user.id", nullable=False)
    entered_at = Column(DateTime(timezone=True), nullable=False)
    replaced_at = Column(DateTime(timezone=True), nullable=True)
    replaced_by_run_id = _fk("court_sync_run.id", ondelete="SET NULL")

    __table_args__ = (
        CheckConstraint(_in("field", COURT_FACT_FIELDS), name="field"),
        Index(
            "uq_notice_court_fact_active", "notice_id", "field", unique=True,
            postgresql_where=text("replaced_at IS NULL AND field <> 'order'"),
        ),
    )
