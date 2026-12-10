"""Request and response models for the notices API (spec 018, plan.md "API contract").

Responses mirror the TS interfaces in frontend/src/lib/types.ts field for field.
Court-record models live in app/notices/court/schemas.py, which imports from here
(never the other way round)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.intake.schemas import AttachmentIn
from app.notices.case_status import CourtStatusLit, PeriodLit

T = TypeVar("T")

ReceivedVia = Literal["courier", "process_server", "post", "email", "hand", "other"]
Priority = Literal["Critical", "High", "Medium", "Low"]
CourtLevelLit = Literal["SC", "HC", "DC", "TRIBUNAL"]
NoticeStatusLit = Literal["draft", "open", "acknowledged", "responded", "escalated", "closed"]
ClosureReasonLit = Literal["closed", "not_ours", "moved_to_intake", "decided"]
ReviewStateLit = Literal[
    "reading", "matching", "needs_review", "passed", "reviewed", "not_applicable"
]
CheckKeyLit = Literal["reading", "entity", "category", "deadline", "court_case"]
MatchStateLit = Literal[
    "none", "queued", "waiting_refresh", "linked", "needs_confirmation", "left_unlinked",
    "unavailable",
]
MatchMethodLit = Literal[
    "cnr_verified", "case_number_match", "single_name_match", "confirmed_by_person",
    "auto_identified",
]
SyncStateLit = Literal["not_verified", "ok", "stale", "failing"]
DeadlineKindLit = Literal["notice", "hearing", "order", "person"]
ConfidenceLit = Literal["high", "medium", "low"]
PartyRoleLit = Literal[
    "petitioner", "respondent", "complainant", "accused", "applicant", "appellant", "other"
]
ActionLit = Literal[
    "edit", "attach_document", "review", "read_again", "acknowledge", "reassign", "draft_reply",
    "record_response", "escalate", "not_ours", "move_to_intake", "close", "mark_sent",
    "add_deadline", "confirm_deadline", "clear_duplicate", "link_case", "refresh_court",
    "enter_court_facts", "legal_hold", "delete", "review_updates", "record_outcome", "add_hearing",
    "record_settlement_offer",
]


RaisedByLit = Literal["us", "them"]
RiskLit = Literal["high", "medium", "low"]
OutcomeLit = Literal["adjourned", "part_heard", "reserved", "not_reached", "order_passed", "decided", "moved",
                     "other"]
ResultLit = Literal["in_favour", "against", "partly", "neutral"]
ScopeLit = Literal["mine", "team", "all"]
RaisedBySourceLit = Literal["auto", "person"]
NoticeStepKeyLit = Literal["received", "ai_read", "check_details", "assign", "acknowledge",
                           "paper_notice", "notice_sent", "response_recorded", "hearings", "close"]
IdentificationLit = Literal["identified", "needs_review", "unlikely"]
DecidedByLit = Literal["auto", "person"]
AliasKindLit = Literal["court_record", "spelling", "abbreviation", "short_form", "former_name",
                       "too_broad"]
KeyDateLit = Literal["next_hearing", "previous_hearing", "case_filed", "notice_issued",
                     "notice_received", "reply_due", "court_retrieved"]
StepStateLit = Literal["done", "now", "next", "skipped"]
NowActionLit = Literal["review", "reassign", "acknowledge", "complete_step", "approve_step",
                       "mark_sent", "record_response", "open_court", "close"]
LegalNeedLit = Literal["advice", "draft_reply", "represent", "other"]


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- requests


class NoticeListParams(BaseModel):
    tab: Literal["open", "needs_review", "confirm_match", "closed", "all", "mine", "to_check"] = "open"
    raised_by: RaisedByLit | None = None
    sort: Literal["newest", "deadline", "priority"] = "newest"  # deadline = next live due date, nulls last
    q: str | None = Field(None, max_length=200)
    legal_entity_id: str | None = None
    category_id: str | None = None
    team_id: str | None = None
    owner_user_id: str | None = None
    status: NoticeStatusLit | None = None
    priority: Priority | None = None
    direction: Literal["received", "sent"] | None = None
    court_level: CourtLevelLit | None = None
    court: str | None = Field(None, max_length=200)
    case_number: str | None = Field(None, max_length=120)
    received_from: date | None = None
    received_to: date | None = None
    deadline_from: date | None = None
    deadline_to: date | None = None
    unacknowledged: bool = False
    unassigned: bool = False
    court_stale: bool = False
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=200)


class DeadlineEntry(BaseModel):
    due_date: date
    title: str = Field(min_length=1, max_length=300)


class NoticeOutgoingCreate(BaseModel):
    subject: str = Field(min_length=1, max_length=300)
    counterparty_name: str = Field(min_length=1, max_length=300)
    legal_entity_id: str
    category_id: str
    notice_date: date | None = None
    summary: str | None = Field(None, max_length=5000)
    priority: Priority | None = None
    reply_deadline: DeadlineEntry | None = None


class DeadlineFactsIn(BaseModel):
    stated: bool = False
    explicit_date: date | None = None
    period_count: int | None = Field(None, ge=0, le=3650)
    period_unit: Literal["days", "business_days", "weeks", "months"] | None = None
    clear_days: bool = False
    runs_from: Literal["notice_date", "receipt", "service", "order_date", "other"] | None = None
    runs_from_text: str | None = Field(None, max_length=300)
    quote: str | None = Field(None, max_length=1000)


# The stored/returned facts have the same fields; one class serves both directions.
NoticeDeadlineFacts = DeadlineFactsIn


class DeadlinePreviewRequest(BaseModel):
    deadline_facts: DeadlineFactsIn
    notice_date: date | None = None
    received_on: date | None = None
    served_on: date | None = None


class NoticePatch(BaseModel):
    """Only fields in model_fields_set are applied; null clears a nullable field."""

    subject: str | None = Field(None, min_length=1, max_length=300)
    summary: str | None = Field(None, max_length=5000)
    counterparty_name: str | None = Field(None, max_length=300)
    notice_date: date | None = None
    received_on: date | None = None
    served_on: date | None = None
    received_via: ReceivedVia | None = None
    priority: Priority | None = None
    draft_reply: str | None = Field(None, max_length=50000)
    raised_by: RaisedByLit | None = None  # null = hand the decision back to Aegis
    department: str | None = None
    risk: RiskLit | None = None
    our_counsel: str | None = Field(None, max_length=300)
    business_contact_user_id: str | None = None


class PartyIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    role: PartyRoleLit


class StepCompleteRequest(BaseModel):
    decision: Literal["done", "approve", "reject"] = "done"
    note: str | None = Field(None, max_length=2000)
    run_id: str | None = None  # None = the opened run
    choice: str | None = Field(None, max_length=40)  # required when the step has options; one of them


class SettlementOfferRequest(BaseModel):
    received_on: date
    note: str | None = Field(None, max_length=2000)


class LegalRequestCreate(BaseModel):
    need: LegalNeedLit
    note: str | None = Field(None, max_length=5000)
    needed_by: date | None = None
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=5)


class NoticeReviewSubmit(BaseModel):
    raised_by: RaisedByLit | None = None  # same meaning as on NoticePatch
    category_id: str | None = None
    legal_entity_id: str | None = None
    subject: str | None = Field(None, min_length=1, max_length=300)
    summary: str | None = Field(None, max_length=5000)
    counterparty_name: str | None = Field(None, max_length=300)
    notice_date: date | None = None
    received_on: date | None = None
    served_on: date | None = None
    court_name: str | None = Field(None, max_length=300)
    court_level: CourtLevelLit | None = None
    case_number: str | None = Field(None, max_length=120)
    case_type: str | None = Field(None, max_length=120)
    case_year: int | None = Field(None, ge=1950, le=2100)
    printed_cnr: str | None = Field(None, pattern=r"^[A-Z0-9]{16}$")
    parties: list[PartyIn] | None = Field(None, max_length=50)
    deadline_facts: DeadlineFactsIn | None = None
    priority: Priority | None = None
    confirm: bool = False


class ReassignRequest(BaseModel):
    owner_user_id: str
    team_id: str | None = None
    reason: str | None = Field(None, max_length=1000)


class ResponseRecord(BaseModel):
    summary: str = Field(min_length=1, max_length=10000)
    responded_on: date


class EscalateRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class ReasonRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class NoteRequest(BaseModel):
    note: str | None = Field(None, max_length=2000)


class MarkSentRequest(BaseModel):
    sent_on: date


class LegalHoldRequest(BaseModel):
    on: bool


class DeadlineCreate(DeadlineEntry):
    pass


class DeadlineReplace(BaseModel):
    due_date: date
    note: str = Field(min_length=1, max_length=1000)


class NoticeCategoryCreate(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_]{1,59}$")
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)


class NoticeCategoryPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)
    active: bool | None = None


class ReorderRequest(BaseModel):
    ids: list[str] = Field(min_length=1)


class NoticeRoutingRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    category_id: str | None = None
    legal_entity_id: str | None = None
    court_level: CourtLevelLit | None = None
    match_priority: Priority | None = None
    team_id: str
    ack_limit_minutes: int = Field(ge=15, le=43200)
    priority: Priority
    active: bool = True


class NoticeRoutingRulePatch(BaseModel):
    """Set-semantics; null clears a condition."""

    name: str | None = Field(None, min_length=1, max_length=120)
    category_id: str | None = None
    legal_entity_id: str | None = None
    court_level: CourtLevelLit | None = None
    match_priority: Priority | None = None
    team_id: str | None = None
    ack_limit_minutes: int | None = Field(None, ge=15, le=43200)
    priority: Priority | None = None
    active: bool | None = None


# --------------------------------------------------------------- responses


class NamedRef(_Out):
    id: str
    name: str


class NoticeRefLink(_Out):
    id: str
    ref: str


class CourtParty(_Out):
    name: str
    role: PartyRoleLit


class NoticeCategory(_Out):
    id: str
    key: str
    name: str
    description: str | None
    active: bool
    sort_order: int


class NoticeCategoryRef(_Out):
    id: str
    key: str
    name: str
    active: bool


class NoticeDeadlineSummary(_Out):
    id: str
    kind: DeadlineKindLit
    due_date: date
    source_label: str
    needs_confirmation: bool
    days_to_due: int


class NoticeCourtSummary(_Out):
    court_case_id: str
    provider_case_id: str
    court_level: CourtLevelLit | None
    status: str | None
    sync_state: SyncStateLit
    next_hearing_date: date | None
    last_success_at: datetime | None
    court_name: str | None
    case_number: str | None
    case_type: str | None


class NoticeRow(_Out):
    id: str
    ref: str
    direction: Literal["received", "sent"]
    status: NoticeStatusLit
    closure_reason: ClosureReasonLit | None
    subject: str | None
    legal_entity: NamedRef | None
    category: NoticeCategoryRef | None
    owner: NamedRef | None
    team: NamedRef | None
    priority: Priority | None
    counterparty_name: str | None
    received_on: date | None
    created_at: datetime
    next_deadline: NoticeDeadlineSummary | None
    court: NoticeCourtSummary | None
    court_match_state: MatchStateLit
    acknowledged: bool
    acknowledged_at: datetime | None
    waiting_minutes: int | None
    review_state: ReviewStateLit
    failed_checks: list[CheckKeyLit]
    possible_duplicate_of: NoticeRefLink | None
    raised_by: RaisedByLit
    raised_by_source: RaisedBySourceLit
    raised_by_reason: str | None


class RaisedCounts(_Out):
    us: int
    them: int


class NoticeListResponse(_Out):
    items: list[NoticeRow]
    total: int
    page: int
    page_size: int


class NoticeViewer(_Out):
    can_see_all: bool
    can_create: bool
    can_update: bool
    is_admin: bool


class NoticeSummaryTabs(_Out):
    open: int
    needs_review: int | None
    confirm_match: int | None
    possible_cases: int | None
    closed: int
    mine: int  # open notices the viewer owns
    to_check: int | None  # needs_review + confirm_match; None without notice:read
    # pending found cases in needs_review + open notices with court_match_state needs_confirmation
    review: int | None


class NoticeNextHearing(_Out):
    hearing_on: date
    notice_id: str
    ref: str
    court_name: str | None


class NoticeSummary(_Out):
    viewer: NoticeViewer
    tabs: NoticeSummaryTabs
    overdue: int
    due_this_week: int
    unacknowledged: int
    unconfirmed_deadlines: int
    court_stale: int
    unassigned: int
    open_raised: RaisedCounts  # open notices by who raised them
    hearings_this_month: int  # live hearing deadlines, today .. end of this month
    next_hearing: NoticeNextHearing | None  # earliest live hearing deadline from today


class AiSuggestion(_Out, Generic[T]):
    value: T | None
    confidence: ConfidenceLit
    page: int | None = None  # page where code found the words (PDF page_map), else None


class NoticeReadingDeadline(_Out):
    facts: NoticeDeadlineFacts | None
    confidence: ConfidenceLit
    page: int | None = None


class NoticeReading(_Out):
    status: Literal["pending", "done", "failed", "not_applicable"]
    failure_reason: str | None
    prompt_version: str | None
    read_at: datetime | None
    category_key: AiSuggestion[str]
    addressed_to: AiSuggestion[str]
    counterparty_name: AiSuggestion[str]
    court_name: AiSuggestion[str]
    court_level: AiSuggestion[CourtLevelLit]
    case_number: AiSuggestion[str]
    case_type: AiSuggestion[str]
    case_year: AiSuggestion[int]
    printed_cnr: AiSuggestion[str]
    parties: AiSuggestion[list[CourtParty]]
    notice_date: AiSuggestion[date]
    received_or_served_date: AiSuggestion[date]
    summary: AiSuggestion[str]
    urgency: AiSuggestion[Priority]
    deadline: NoticeReadingDeadline


class NoticeCheckResult(_Out):
    key: CheckKeyLit
    passed: bool
    detail: str


class NoticeReview(_Out):
    state: ReviewStateLit
    checks: list[NoticeCheckResult]
    reason: str | None
    reviewed_by: NamedRef | None
    reviewed_at: datetime | None


class NoticeDocument(_Out):
    id: str
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    role: Literal["original", "email_body", "attachment"]
    text_status: Literal["pending", "done", "failed"]
    extraction_method: str | None
    extraction_quality: float | None
    ocr_used: bool
    created_at: datetime
    document_date: date | None
    document_date_source: Literal["reading", "person"] | None


class NoticeDeadline(_Out):
    id: str
    kind: DeadlineKindLit
    state: Literal["active", "superseded", "cancelled"]
    title: str | None
    due_date: date
    source_kind: Literal["notice_wording", "order_wording", "court_record", "person"]
    source_label: str
    source_quote: str | None
    formula: str | None
    needs_confirmation: bool
    confirmed_by: NamedRef | None
    confirmed_at: datetime | None
    entered_by: NamedRef | None
    court_case_id: str | None
    court_order_id: str | None
    superseded_by_id: str | None
    superseded_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    last_reminder_stage: Literal["t7", "t3", "due", "overdue"] | None
    last_reminder_at: datetime | None
    days_to_due: int
    created_at: datetime


class NoticeEvent(_Out):
    id: str
    kind: str
    body: str
    actor: NamedRef | None
    data: dict[str, Any] | None
    created_at: datetime


class NoticeAck(_Out):
    due_at: datetime | None
    limit_minutes: int | None
    acknowledged_at: datetime | None
    acknowledged_by: NamedRef | None
    channel: Literal["web", "api"] | None
    reminded_at: datetime | None
    escalated_at: datetime | None


class NoticeRouting(_Out):
    rule: NamedRef | None
    routed_at: datetime | None
    via: Literal["rotation", "team_lead", "default_team", "default_team_lead", "none"] | None


class NoticeCourtReference(_Out):
    court_name: str | None
    court_level: CourtLevelLit | None
    case_number: str | None
    case_type: str | None
    case_year: int | None
    printed_cnr: str | None


class NoticeWorkflowStep(_Out):
    id: str
    name: str
    kind: Literal["system", "task", "approval"]
    notice_step: NoticeStepKeyLit | None
    state: StepStateLit
    who: str | None
    done_at: datetime | None
    due_at: datetime | None
    note: str | None  # e.g. "No court case linked", "Sent back: <note>"


TriggerLit = Literal["opened", "hearing_upcoming", "order_direction", "ruling_against", "settlement_offer"]


class RunStep(NoticeWorkflowStep):
    options: list[str] | None = None
    choice: str | None = None


class NoticeWorkflowNow(_Out):
    step_id: str
    action: NowActionLit | None
    can_act: bool
    needed: str | None  # what the step needs
    pending: str | None  # "Then approval by <who>" when the next step is an approval
    blocked: str | None  # why it cannot move; None = not blocked


class NoticeRun(_Out):
    id: str
    trigger: TriggerLit
    workflow_name: str | None
    anchor_date: date | None
    label: str  # "Hearing on 4 Dec", "Order of 2 Dec: <deadline>", "Ruling on 4 Dec", "Settlement offer of 4 Dec"
    status: Literal["open", "done", "cancelled"]
    steps: list[RunStep]
    now: NoticeWorkflowNow | None


class ActionItem(_Out):
    notice_id: str
    title: str
    run_id: str | None
    step_id: str
    step_name: str
    kind: Literal["task", "decision", "approval"]
    due_at: datetime | None
    overdue: bool
    trigger: TriggerLit
    can_act: bool


class NoticeWorkflowView(_Out):
    workflow_id: str | None
    workflow_name: str | None
    steps: list[NoticeWorkflowStep]  # [] when no notice workflow exists
    now: NoticeWorkflowNow | None
    in_court: bool = False  # the intake is done and the court record carries the case (A5.7)


class NoticeLegalRequest(_Out):
    id: str
    ref: str
    subject: str | None
    need: LegalNeedLit | None  # None for escalations / moves from before A2
    needed_by: date | None
    status: str
    stage: str
    step: str | None
    owner: NamedRef | None
    submitted_at: datetime


class NoticeLegalRequests(_Out):
    items: list[NoticeLegalRequest]
    workflow_name: str | None
    workflow_steps: list[str]


class KeyDate(_Out):
    key: KeyDateLit
    label: str
    value: date | None  # None = "Unavailable" (court_retrieved uses `at`)
    at: datetime | None  # court_retrieved only
    source: str | None
    note: str | None  # why unavailable


class CaseIdentification(_Out):
    candidate_id: str
    decided_by: DecidedByLit
    decided_by_user: NamedRef | None
    decided_at: datetime
    score: float
    matched_aliases: list[str]
    matched_party: str | None
    our_role: str | None


class Hearing(_Out):
    id: str
    hearing_date: date
    source: Literal["court", "person"]
    purpose: str | None
    outcome: OutcomeLit | None
    result: ResultLit | None
    next_date: date | None
    note: str | None
    recorded_by: NamedRef | None
    recorded_at: datetime | None
    outcome_due: bool


class CourtUpdate(_Out):
    id: str
    notice_id: str
    title: str
    kind: Literal["order", "status", "stage", "decided"]
    field: str
    old_value: Any
    new_value: Any
    at: datetime
    source: Literal["change", "record"]
    can_review: bool
    reviewed_at: datetime | None
    reviewed_by: NamedRef | None
    review_note: str | None


class DocumentPatch(BaseModel):
    document_date: date | None  # null clears; source becomes "person"


class NoticeDetail(NoticeRow):
    identification: CaseIdentification | None  # the confirmed discovery candidate that opened this case file
    key_dates: list[KeyDate]  # always the 7 keys, in KeyDateLit order
    workflow: NoticeWorkflowView  # the empty view until the notice workflow exists
    legal_requests: int  # intake requests with notice_id = this notice
    source: Literal["upload", "email", "discovery", "outgoing"]
    received_via: ReceivedVia | None
    served_on: date | None
    notice_date: date | None
    summary: str | None
    parties: list[CourtParty]
    court_reference: NoticeCourtReference
    court_match_method: MatchMethodLit | None
    deadline_facts: NoticeDeadlineFacts | None
    reading: NoticeReading | None
    review: NoticeReview
    documents: list[NoticeDocument]
    deadlines: list[NoticeDeadline]
    events: list[NoticeEvent]
    ack: NoticeAck
    routing: NoticeRouting
    priority_set_by: Literal["person", "rule"] | None
    draft_reply: str | None
    draft_reply_at: datetime | None
    draft_reply_generated: bool | None
    response_summary: str | None
    responded_on: date | None
    responded_by: NamedRef | None
    intake_request: NoticeRefLink | None
    closed_at: datetime | None
    closed_by: NamedRef | None
    closure_note: str | None
    legal_hold: bool
    allowed_actions: list[ActionLit]
    # A5.10 additions. Defaults keep detail working until the detail builder fills them (T103).
    court_status: CourtStatusLit = "closed"
    court_data_stale: bool = False
    department: str | None = None
    department_source: Literal["ai", "user"] | None = None
    risk: RiskLit | None = None
    our_counsel: str | None = None
    counsel_suggestions: list[str] = Field(default_factory=list)
    business_contact: NamedRef | None = None
    next_hearing: Hearing | None = None
    outcomes_due: int = 0
    court_updates: list[CourtUpdate] = Field(default_factory=list)
    to_review: int = 0
    runs: list[NoticeRun] = Field(default_factory=list)  # open first, then the last 20 done / cancelled


class DeadlinePreview(_Out):
    due: date | None
    formula: str | None
    reason: str | None
    needs_person: bool


class NoticeAssigneeUser(_Out):
    id: str
    name: str
    teams: list[NamedRef]


class NoticeAssignees(_Out):
    users: list[NoticeAssigneeUser]
    teams: list[NamedRef]


class NoticeRoutingRule(_Out):
    id: str
    name: str
    category: NoticeCategoryRef | None
    legal_entity: NamedRef | None
    court_level: CourtLevelLit | None
    match_priority: Priority | None
    team: NamedRef
    ack_limit_minutes: int
    priority: Priority
    sort_order: int
    active: bool
    specificity: int
    created_at: datetime
    updated_at: datetime


# ------------------------------------------------------------------ search names (addendum A1)

class SearchNamesEntity(BaseModel):
    id: str
    name: str
    aliases: list[str]
    updated_at: datetime


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class SearchNamesResolve(BaseModel):
    entity: SearchNamesEntity | None
    normalized: str


class AliasSuggestion(BaseModel):
    name: str
    source: Literal["rule", "ai", "court"]
    kind: AliasKindLit = "spelling"
    note: str | None = None
    preselected: bool = True


class EntitySearchStatus(_Out):
    on: bool
    schedule: str
    reason: str | None
    price_per_search_inr: float  # one search page at the plan's price


class DiscoveryNameResult(_Out):
    name: str
    pages: int
    results: int
    state: Literal["pending", "done", "failed", "stopped"]
    note: str | None


class DiscoveryRun(_Out):
    id: str  # job_run.id
    legal_entity_id: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    all_years: bool  # False = the daily run (filings in the last 30 days)
    started_at: datetime | None
    finished_at: datetime | None
    names: list[DiscoveryNameResult]
    searches: int
    cost_inr: float  # searches x price (the ledger is the exact figure)
    results: int  # hits over every page and name
    distinct: int  # distinct CNRs
    duplicates_merged: int  # results - distinct
    new_cases: int
    already_on_file: int
    identified: int
    needs_review: int
    unlikely: int
    failure_reason: str | None  # job failure.reason


class DiscoveryStart(_Out):
    started: bool
    reason: str | None
    run: DiscoveryRun | None


class NoticeEntity(_Out):
    id: str
    name: str
    aliases: list[str]
    updated_at: datetime
    added_by: NamedRef | None
    monitored: bool  # at least one court search was started for it
    cases: int  # its discovery candidates, any status
    to_review: int  # pending + needs_review
    confirmed: int
    pages_per_name: float
    last_run: DiscoveryRun | None
    cost_30d_inr: float


class NoticeEntitiesOverview(_Out):
    search: EntitySearchStatus
    entities: list[NoticeEntity]


class AliasSuggestions(BaseModel):
    entity_id: str
    suggestions: list[AliasSuggestion]
    ai_available: bool
    ai_message: str | None = None


class SearchNamesSave(BaseModel):
    aliases: list[str]


class SearchNamesSaved(BaseModel):
    entity: SearchNamesEntity
    added: list[str]
    removed: list[str]


# ------------------------------------------------------------------ boards


class CaseListParams(BaseModel):
    state: Literal["active", "history"] = "active"  # history = closed
    legal_entity_id: str | None = None
    raised_by: RaisedByLit | None = None
    court_status: CourtStatusLit | None = None
    department: str | None = None  # "none" = not set
    risk: Literal["high", "medium", "low", "none"] | None = None
    court: str | None = None
    age: Literal["lt1", "1to2", "2to5", "5plus", "unknown"] | None = None
    period: PeriodLit = "all"  # history: decided inside it
    mine: bool = False
    team: bool = False
    waiting_on_me: bool = False
    blocked: bool = False
    no_owner: bool = False
    no_counsel: bool = False
    outcome_missing: bool = False
    to_review: bool = False
    q: str | None = Field(None, max_length=100)
    sort: Literal["hearing", "last_move", "title", "filed", "decided", "risk"] = "hearing"
    desc: bool = False
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=100)


class CaseConfirmation(_Out):
    by: Literal["auto", "person", "paper"]  # paper = registered from a paper notice / recorded by us
    person: NamedRef | None
    score: float | None
    at: datetime


class CaseWorkflowSummary(_Out):
    step_name: str | None
    step_index: int | None  # 1-based index of the current step
    steps_total: int
    who: str | None
    blocked: str | None


class CasePaper(_Out):
    state: Literal["received", "awaiting", "ours_sent", "none"]
    date: date | None


class CaseRow(_Out):
    id: str
    ref: str
    title: str  # subject, else case_title of the linked case's parties
    source: Literal["upload", "email", "discovery", "outgoing"]
    raised_by: RaisedByLit
    legal_entity: NamedRef | None
    case_number: str | None  # linked court case, else the notice's own reference
    court_name: str | None
    next_hearing_date: date | None  # linked court case only
    case_status: str | None  # linked court case only
    confirmation: CaseConfirmation
    workflow: CaseWorkflowSummary | None  # None when closed or no notice workflow fits
    paper: CasePaper
    orders: int
    orders_downloaded: int
    status: NoticeStatusLit
    closure_reason: ClosureReasonLit | None
    court_status: CourtStatusLit
    court_data_stale: bool
    stage: str | None
    last_move: date | None
    decided_on: date | None
    department: str | None
    risk: RiskLit | None
    our_counsel: str | None
    owner: NamedRef | None
    last_outcome: OutcomeLit | None
    outcomes_due: int
    to_review: int


class CaseCounts(_Out):
    active: int
    history: int


class CaseListResponse(_Out):
    items: list[CaseRow]
    total: int
    page: int
    page_size: int
    counts: CaseCounts  # ignore `state`, honour the other filters


class WorkflowListParams(BaseModel):
    scope: Literal["mine", "team", "all"] = "mine"
    blocked_only: bool = False
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=100)


class WorkflowRow(_Out):
    notice_id: str
    ref: str
    title: str
    raised_by: RaisedByLit
    legal_entity: NamedRef | None
    court_name: str | None
    next_hearing_date: date | None
    workflow_name: str | None
    step_name: str
    step_index: int  # 1-based
    steps_total: int
    action: NowActionLit | None
    who: str | None
    needed: str | None
    blocked: str | None
    due_at: datetime | None


class WorkflowCounts(_Out):
    mine: int  # owner is me, or I am who the current task/approval resolves to
    team: int  # notice.team_id is one of my active teams
    all: int  # every visible open notice with a current step


class WorkflowListResponse(_Out):
    items: list[WorkflowRow]
    total: int
    page: int
    page_size: int
    counts: WorkflowCounts


# ------------------------------------------------------------------ week, fix list, hearings, bulk (A5.10)


class WeekParams(BaseModel):
    scope: ScopeLit = "mine"
    period: PeriodLit = "90d"


class DiaryItem(_Out):
    notice_id: str
    title: str
    date: date
    kind: Literal["hearing", "deadline"]
    hearing_id: str | None
    deadline_label: str | None
    overdue: bool
    court_name: str | None
    case_number: str | None
    stage: str | None
    purpose: str | None
    owner: NamedRef | None
    risk: RiskLit | None
    department: str | None
    last_outcome: OutcomeLit | None
    court_status: CourtStatusLit
    court_data_stale: bool
    raised_by: RaisedByLit  # who started the case; the cause list shows "Filed by us" / "Against us"
    our_counsel: str | None


class OutcomeDue(_Out):
    notice_id: str
    hearing_id: str
    title: str
    hearing_date: date
    court_name: str | None
    purpose: str | None
    owner: NamedRef | None
    suggested_next_date: date | None  # pre-fill from the court record
    court_business: str | None
    can_record: bool


class CountRow(_Out):
    key: str | None
    label: str
    count: int


class WeekMetrics(_Out):  # over the scope's cases
    status: dict[CourtStatusLit, int]  # open now; "closed" = decided inside the period (decided_on_expr)
    department: list[CountRow]
    risk: list[CountRow]
    side: dict[RaisedByLit, int]
    period: dict[Literal["new", "heard", "rulings", "decided"], int]


class CourtData(_Out):
    sync_on: bool
    last_checked_at: datetime | None
    stale_cases: int


class NoticeWeek(_Out):
    today: date
    scope: ScopeLit
    period: PeriodLit
    diary: list[DiaryItem]
    diary_total: int  # overdue + today .. today+13, max 200
    outcomes_due: list[OutcomeDue]
    outcomes_due_total: int  # max 100, oldest first
    recent: list[CourtUpdate]
    recent_total: int  # last 14 days, newest first, max 50
    actions: list[ActionItem] = Field(default_factory=list)  # my / my team's current steps, by due date, max 100
    actions_total: int = 0
    metrics: WeekMetrics
    court_data: CourtData


class FixSection(_Out):
    key: Literal["outcome_missing", "no_owner", "no_department", "no_risk", "no_counsel",
                 "orders_not_downloaded", "court_stale", "found_to_review"]
    count: int


class FixList(_Out):
    sections: list[FixSection]  # the tables come from /notices/cases with the matching filter


class HearingList(_Out):
    upcoming: list[Hearing]
    past: list[Hearing]  # tracked rows
    record_history: list[dict]  # court_case.record.hearings, newest first, read-only
    can_record: bool
    can_add: bool


class HearingCreate(BaseModel):
    hearing_date: date
    purpose: str | None = Field(None, max_length=300)


class OutcomeRequest(BaseModel):
    outcome: Literal["adjourned", "part_heard", "reserved", "not_reached", "order_passed", "decided", "other"]
    result: ResultLit | None = None  # required for order_passed / decided, else 422
    next_date: date | None = None  # must be after hearing_date
    note: str | None = Field(None, max_length=2000)


class ReviewUpdatesRequest(BaseModel):
    change_ids: list[str] | None = Field(None, max_length=200)
    note: str | None = Field(None, max_length=1000)


class BulkRequest(BaseModel):
    notice_ids: list[str] = Field(min_length=1, max_length=100)
    action: Literal["set_department", "set_risk", "reassign", "review_updates"]
    department: str | None = None
    risk: RiskLit | None = None
    owner_user_id: str | None = None
    team_id: str | None = None
    note: str | None = Field(None, max_length=1000)


class BulkFailure(_Out):
    notice_id: str
    reason: str


class BulkResult(_Out):
    done: list[str]
    failed: list[BulkFailure]
