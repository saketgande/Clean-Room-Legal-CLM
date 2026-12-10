"""Court-record request and response models (spec 018). Mirrors the court block of
frontend/src/lib/types.ts. Imports shared pieces from app.notices.schemas; the
reverse import never happens."""

from __future__ import annotations

from datetime import date, datetime
from datetime import date as Date
from itertools import pairwise
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.notices.schemas import (
    CourtLevelLit,
    CourtParty,
    DecidedByLit,
    DiscoveryRun,
    IdentificationLit,
    MatchMethodLit,
    MatchStateLit,
    NamedRef,
    SyncStateLit,
    _Out,
)

T = TypeVar("T")

ErrorCodeLit = Literal[
    "CASE_NOT_FOUND", "OUT_OF_CREDITS", "RATE_LIMITED", "AUTH_FAILED", "PROVIDER_DOWN",
    "REFRESH_TIMEOUT", "FORMAT_CHANGED", "GATE_CLOSED", "BLOCKED",
]
SpendPurposeLit = Literal[
    "match", "schedule", "manual", "final_check", "link", "discovery", "order_text",
    "order_document", "provider_check",
]


# ---------------------------------------------------------------- requests


class CourtSearchRequest(BaseModel):
    """At least one of cnr / case_number / party_name (checked by the service so the
    422 carries a plain sentence)."""

    cnr: str | None = Field(None, pattern=r"^[A-Z0-9]{16}$")
    case_number: str | None = Field(None, max_length=120)
    court_level: CourtLevelLit | None = None
    filing_year: int | None = Field(None, ge=1950, le=2100)
    party_name: str | None = Field(None, min_length=2, max_length=300)


class CourtLinkRequest(BaseModel):
    candidate_id: str


class CourtOrderFact(BaseModel):
    order_date: date
    description: str = Field(min_length=1, max_length=500)


class CourtFactsRequest(BaseModel):
    """At least one field (checked by the service)."""

    next_hearing_date: date | None = None
    status: str | None = Field(None, min_length=1, max_length=200)
    stage: str | None = Field(None, min_length=1, max_length=200)
    order: CourtOrderFact | None = None


class CourtSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monthly_budget_inr: float | None = Field(None, ge=0)
    alert_thresholds_pct: list[int] | None = Field(None, min_length=1, max_length=3)
    auto_checks: bool | None = None
    check_every_days: int | None = Field(None, ge=1, le=30)
    daily_window_days: int | None = Field(None, ge=1, le=30)

    @field_validator("alert_thresholds_pct")
    @classmethod
    def _ascending(cls, v: list[int] | None) -> list[int] | None:
        if v is None:
            return v
        if any(not 1 <= p <= 200 for p in v) or any(a >= b for a, b in pairwise(v)):
            raise ValueError("Thresholds must be between 1 and 200, each higher than the last.")
        return v


class DiscoveryParams(BaseModel):
    legal_entity_id: str | None = None
    identification: IdentificationLit | None = None
    decision: Literal["pending", "decided", "all"] = "all"
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=200)


class DecisionRequest(BaseModel):
    reason: str | None = Field(None, max_length=500)


class IdentificationSettingsPatch(BaseModel):
    auto_min: float = Field(ge=0, le=1)
    review_min: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _ordered(self):
        if self.review_min >= self.auto_min:
            raise ValueError("The review floor must be below the automatic level.")
        return self


# --------------------------------------------------------------- responses


class CourtValue(_Out, Generic[T]):
    value: T | None
    label: Literal["court_record", "entered_by", "not_verified"]
    label_text: str
    available: bool
    provider_updated_at: datetime | None
    checked_at: datetime | None
    entered_by: NamedRef | None
    entered_at: datetime | None


class CourtCase(_Out):
    id: str
    provider_case_id: str
    is_official_cnr: bool
    court_level: CourtLevelLit | None
    court_name: str | None
    case_number: str | None
    case_type: str | None
    filing_year: int | None
    title: str | None
    sync_state: SyncStateLit
    check_frequency: Literal["daily", "weekly", "stopped"]
    last_checked_at: datetime | None
    last_success_at: datetime | None
    provider_updated_at: datetime | None
    consecutive_failures: int
    disposed_on: date | None


class CourtHearing(_Out):
    date: Date
    purpose: str | None
    judge: str | None


class CourtOrder(_Out):
    id: str
    kind: Literal["interim", "judgment"]
    order_date: date | None
    description: str | None
    text_state: Literal["pending", "fetched", "unavailable", "skipped"]
    deadline_state: Literal["pending", "read", "none_found", "failed", "no_text", "skipped"]
    has_file: bool
    retrieved_at: datetime | None


class CourtChange(_Out):
    id: str
    field: str
    old_value: Any
    new_value: Any
    source: Literal["court_record", "person"]
    changed_by: NamedRef | None
    provider_updated_at: datetime | None
    fetched_at: datetime
    alerted: bool
    sync_run_id: str | None
    created_at: datetime


class CourtRun(_Out):
    id: str
    trigger: Literal["schedule", "manual", "match", "final_check", "link"]
    status: Literal["queued", "refreshing", "reading", "done", "failed"]
    result: Literal["updated", "unchanged", "failed"] | None
    error_code: ErrorCodeLit | None
    error_message: str | None
    requested_by: NamedRef | None
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    cost_inr: float
    fields_changed: list[str]


class NoticeCourtFact(_Out):
    id: str
    field: Literal["next_hearing_date", "status", "stage", "order"]
    value: Any
    entered_by: NamedRef
    entered_at: datetime
    replaced_at: datetime | None


class CourtCandidate(_Out):
    id: str
    purpose: Literal["match", "discovery"]
    notice_id: str | None
    legal_entity: NamedRef | None
    provider_case_id: str
    court_level: CourtLevelLit | None
    court_name: str | None
    case_number: str | None
    case_type: str | None
    filing_year: int | None
    filing_date: date | None
    parties: list[CourtParty]
    matched_name: str | None
    matched_party: str | None
    similar_name: bool
    status: Literal["pending", "linked", "confirmed", "rejected", "superseded"]
    decided_by: NamedRef | None
    decided_at: datetime | None
    created_notice_id: str | None
    created_at: datetime


class CourtGate(_Out):
    enabled: bool
    mode: Literal["live", "mock", "off"]


class CourtMatch(_Out):
    state: MatchStateLit
    method: MatchMethodLit | None
    linked_by: NamedRef | None
    linked_at: datetime | None
    reason: str | None


class CourtPanelValues(_Out):
    status: CourtValue[str]
    stage: CourtValue[str]
    next_hearing_date: CourtValue[date]
    last_hearing_date: CourtValue[date]
    decision_date: CourtValue[date]
    disposal_type: CourtValue[str]
    judges: CourtValue[list[str]]
    court_number: CourtValue[str]
    parties: CourtValue[list[CourtParty]]
    advocates: CourtValue[list[str]]
    service_details: CourtValue[list[str]] | None


class CourtRefreshState(_Out):
    allowed: bool
    remaining_this_hour: int
    next_allowed_at: datetime | None


class CourtPanel(_Out):
    notice_id: str
    gate: CourtGate
    match: CourtMatch
    case: CourtCase | None
    values: CourtPanelValues
    hearings: list[CourtHearing]
    orders: list[CourtOrder]
    recent_changes: list[CourtChange]
    manual_facts: list[NoticeCourtFact]
    last_run: CourtRun | None
    official_portal_url: str
    refresh: CourtRefreshState
    candidates: list[CourtCandidate]
    our_party: str | None = None


class CourtHistory(_Out):
    runs: list[CourtRun]
    changes: list[CourtChange]
    total_runs: int
    total_changes: int
    page: int
    page_size: int


class CourtRefreshResponse(_Out):
    outcome: Literal["queued", "gate_closed", "already_running"]
    message: str
    run: CourtRun | None
    remaining_this_hour: int
    next_allowed_at: datetime | None


EvidenceSignalLit = Literal["legal_name", "exact_name", "name_with_extra_words", "similar_name_only",
                            "no_party_match", "short_alias", "several_names", "confirmed_before",
                            "rejected_before", "usual_case_type"]


class IdentificationEvidence(_Out):
    signal: EvidenceSignalLit
    detail: str
    weight: float  # signed contribution, e.g. 0.85, -0.15


class IdentifiedCase(_Out):
    id: str
    legal_entity: NamedRef | None
    provider_case_id: str  # CNR
    title: str
    case_number: str | None
    case_type: str | None
    court_name: str | None
    court_level: CourtLevelLit | None
    parties: list[CourtParty]
    matched_party: str | None
    matched_aliases: list[str]
    our_role: str | None
    case_status: str | None
    decided_in_court: bool
    filing_date: date | None
    registration_date: date | None
    next_hearing_date: date | None
    decision_date: date | None
    retrieved_at: datetime
    score: float  # 0 when an old row has none
    identification: IdentificationLit  # "unlikely" when an old row has none
    evidence: list[IdentificationEvidence]
    uncertainties: list[str]
    missing: list[str]
    ai_leaning: Literal["ours", "not_ours", "unsure"] | None
    ai_explanation: str | None
    status: Literal["pending", "confirmed", "rejected"]
    decided_by: DecidedByLit | None
    decided_by_user: NamedRef | None
    decided_at: datetime | None
    decision_reason: str | None
    notice_id: str | None  # the case file (created_notice_id)
    workflow_started: bool
    created_at: datetime


class IdentificationCounts(_Out):  # honour legal_entity_id + decision, ignore identification
    total: int
    identified: int
    needs_review: int
    unlikely: int


class ThresholdPair(_Out):
    auto_min: float
    review_min: float


class DiscoveryResponse(_Out):
    run: DiscoveryRun | None  # latest run of legal_entity_id; None without that filter
    counts: IdentificationCounts
    thresholds: ThresholdPair
    items: list[IdentifiedCase]
    total: int
    page: int
    page_size: int


class ConfirmResult(_Out):
    candidate: IdentifiedCase
    notice_id: str
    workflow_started: bool  # False for a decided case (history) or when no notice workflow fits


class ThresholdBand(_Out):
    band: IdentificationLit
    ours: int
    not_ours: int


class ThresholdValidation(_Out):
    labelled: int
    bands: list[ThresholdBand]
    wrong_auto: int  # a person said not ours, but the score reaches auto_min
    missed: int  # a person said ours, but the score is below review_min
    note: str | None


class IdentificationSettings(_Out):
    auto_min: float
    review_min: float
    validation: ThresholdValidation


class CourtProviderStatus(_Out):
    configured: bool
    key_valid: bool | None
    blocked: Literal["auth"] | None
    last_checked_at: datetime | None
    last_error_code: ErrorCodeLit | None
    out_of_credits_since: datetime | None


class CourtAdminGate(CourtGate):
    environment: str
    warning: str | None


class SpendByPurpose(_Out):
    purpose: SpendPurposeLit
    calls: int
    cost_inr: float


class CourtAdminSpend(_Out):
    month: str
    total_inr: float
    budget_inr: float | None
    pct_of_budget: float | None
    by_purpose: list[SpendByPurpose]
    thresholds_pct: list[int]
    alerts_sent_pct: list[int]


class CourtAdminHealth(_Out):
    ok: int
    stale: int
    not_verified: int
    failing: int
    stopped: int
    total: int
    refreshable: int  # stale / failing / not-verified cases with an open notice and no check running
    refresh_estimate_inr: float  # their refresh + record price; new orders found add to it


class CourtRefreshStaleResult(_Out):
    queued: int
    already_running: int


class CourtAdminAlias(_Out):
    legal_entity_id: str
    name: str
    aliases: list[str]
    active: bool


class CourtAdminSettings(_Out):
    monthly_budget_inr: float | None
    alert_thresholds_pct: list[int]
    auto_checks: bool
    check_every_days: int
    daily_window_days: int


class CourtStaleDays(_Out):
    daily: int
    weekly: int


class CourtSchedule(_Out):
    sync_time_ist: str
    discovery_time_ist: str
    poll_every_minutes: int
    daily_when: list[str]
    weekly_when: str
    final_checks_days: list[int]
    stale_days: CourtStaleDays
    failures_before_not_verified: int
    refresh_wait_minutes: int


class CourtAdminOverview(_Out):
    gate: CourtAdminGate
    provider: CourtProviderStatus
    spend: CourtAdminSpend
    health: CourtAdminHealth
    aliases: list[CourtAdminAlias]
    settings: CourtAdminSettings
    schedule: CourtSchedule
