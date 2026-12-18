from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.intake import request_summary as rs

# ---- requests -------------------------------------------------------------

class AttachmentIn(BaseModel):
    filename: str = Field(min_length=1, max_length=300)
    mime_type: str = "application/octet-stream"
    content_b64: str


def _cut(v, n):
    return rs.clean_text(v)[:n] if isinstance(v, str) else ""


def _answer(v):
    if isinstance(v, str):
        return _cut(v, rs.ANSWER_CUT)
    if isinstance(v, list):
        return [_cut(x, 200) for x in v[:20] if isinstance(x, str)]
    return None


def _dicts(v, cap):
    return [x for x in v if isinstance(x, dict)][:cap] if isinstance(v, list) else []


class SummaryDiffers(BaseModel):
    key: str = Field(max_length=60)
    label: str = ""  # replaced by the form's label on filing
    answer: str = ""


class ExtraInstruction(BaseModel):
    text: str
    differs: list[SummaryDiffers] = Field(default_factory=list)


class AcceptedChange(BaseModel):
    key: str = Field(max_length=60)
    label: str = ""
    old: str | list[str] | None = None
    new: str | list[str] | None = None


class RequestSummaryFiling(BaseModel):
    """The box as filed. Malformed parts are dropped, never refused (FR-9); the only refusal is the
    word limit (FR-32)."""

    text: str | None = None
    instructions: list[ExtraInstruction] = Field(default_factory=list)
    accepted: list[AcceptedChange] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _clean(cls, v):
        if not isinstance(v, dict):
            return {}
        text = _cut(v.get("text"), rs.TEXT_CUT) if isinstance(v.get("text"), str) else None
        instructions = []
        for i in _dicts(v.get("instructions"), rs.MAX_INSTRUCTIONS + 1):
            t = _cut(i.get("text"), rs.CHAR_LIMIT + 1)
            if t:
                instructions.append({"text": t, "differs": [
                    {"key": _cut(d.get("key"), 60), "label": _cut(d.get("label"), 200),
                     "answer": _cut(d.get("answer"), rs.ANSWER_CUT)}
                    for d in _dicts(i.get("differs"), rs.MAX_DIFFERS) if _cut(d.get("key"), 60)]})
        accepted = [{"key": _cut(a.get("key"), 60), "label": _cut(a.get("label"), 200),
                     "old": _answer(a.get("old")), "new": _answer(a.get("new"))}
                    for a in _dicts(v.get("accepted"), rs.MAX_ACCEPTED) if _cut(a.get("key"), 60)]
        return {"text": text or None, "instructions": instructions, "accepted": accepted}

    @model_validator(mode="after")
    def _limit(self):
        if (len(self.instructions) > rs.MAX_INSTRUCTIONS
                or sum(len(i.text.split()) for i in self.instructions) > rs.WORD_LIMIT
                or sum(len(i.text) for i in self.instructions) > rs.CHAR_LIMIT):
            raise ValueError(rs.LIMIT_MESSAGE)
        return self


class RequestSummaryResponse(BaseModel):
    text: str | None
    at: datetime | None
    by_name: str | None
    instructions: list[ExtraInstruction]


class RequestCreate(BaseModel):
    type_label: str
    subject: str | None = None
    department: str | None = None
    priority: str = Field(default="Medium", pattern="^(Critical|High|Medium|Low)$")
    description: str = ""
    field_values: dict | None = None
    requester_name: str | None = None
    source: str = Field(default="form", pattern="^(form|copilot|email|api|seed)$")
    # Files sent with the filing itself: every one is checked before anything is
    # saved, so a bad file files nothing instead of leaving a half-made request.
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=5)
    # A retry with the same key returns the original request instead of filing a
    # second one (external agents retry on timeouts they cannot see the outcome of).
    idempotency_key: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._:-]{8,128}$")
    summary: RequestSummaryFiling | None = None


class DraftSave(BaseModel):
    form_key: str
    title: str | None = None
    values: dict = Field(default_factory=dict)
    parent_contract_id: str | None = None
    page_index: int = Field(default=0, ge=0, le=7)
    visited: int = Field(default=1, ge=1, le=8)
    summary_box: dict | None = None


class DraftResponse(BaseModel):
    id: str
    form_key: str
    title: str | None = None
    values: dict
    parent_contract_id: str | None = None
    page_index: int
    visited: int
    summary_box: dict | None = None
    created_at: datetime
    updated_at: datetime


class RequestUpdate(BaseModel):
    stage: str | None = None
    priority: str | None = Field(default=None, pattern="^(Critical|High|Medium|Low)$")
    department: str | None = None
    description: str | None = None
    field_values: dict | None = None
    work_status: str | None = Field(
        default=None, pattern="^(not_started|in_progress|blocked|delivered)$"
    )


class RequestAnswers(BaseModel):
    """Answers only (POST /intake/requests/{id}/answers): what the requester may change on their own request."""
    field_values: dict | None = None
    missing_info_answers: dict[str, str] | None = None
    description: str | None = None


class RequestCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class RequestCommentResponse(BaseModel):
    id: str
    request_id: str
    body: str
    visibility: str
    author_user_id: str | None = None
    author: str | None = None
    created_at: datetime


class WorkflowStep(BaseModel):
    label: str
    stage: str
    done: bool
    active: bool


class HandoffCreate(BaseModel):
    to_holder: str = Field(pattern="^(agent|human|queue)$")
    to_user_id: str | None = None
    reason: str | None = None
    sync_assignee: bool = True


class HandoffResponse(BaseModel):
    id: str
    from_holder: str | None = None
    to_holder: str
    to_user_id: str | None = None
    to_label: str | None = None
    reason: str | None = None
    actor_type: str
    created_at: str | None = None


class TriageActionRequest(BaseModel):
    # Request-management actions (triage verdicts removed).
    action: str = Field(pattern="^(reassigned|manual_close|snoozed|escalate)$")
    assignee_user_id: str | None = None  # reassigned
    snoozed_until: str | None = None      # snoozed (ISO)
    comment: str | None = None


class TaskCreateReq(BaseModel):
    title: str
    description: str | None = None
    assignee_user_id: str | None = None
    sort_order: int = 100


class TaskUpdateReq(BaseModel):
    title: str | None = None
    description: str | None = None
    assignee_user_id: str | None = None
    status: str | None = Field(default=None, pattern="^(open|in_progress|blocked|done)$")
    sort_order: int | None = None


class TaskResponse(BaseModel):
    id: str
    request_id: str
    title: str
    description: str | None = None
    assignee_user_id: str | None = None
    assignee_label: str | None = None
    status: str
    sort_order: int
    effort_minutes: int


class AssigneeResponse(BaseModel):
    id: str
    name: str
    email: str


# ---- teams / pools --------------------------------------------------------

class TeamMemberSpec(BaseModel):
    user_id: str
    capacity: int = 0
    active: bool = True
    is_lead: bool | None = None  # None = leave as is, so older clients never clear the lead


class TeamMemberResponse(BaseModel):
    id: str
    user_id: str
    name: str
    capacity: int
    active: bool
    open_count: int = 0
    is_lead: bool = False


class TeamCreate(BaseModel):
    key: str
    name: str
    description: str | None = None
    strategy: str = Field(default="least_loaded", pattern="^(least_loaded|round_robin)$")
    overflow_team_id: str | None = None
    sort_order: int = 100
    expertise: list[str] = Field(default_factory=list)  # matter categories this team owns
    departments: list[str] = Field(default_factory=list)  # business units this team serves
    is_default_intake: bool = False
    members: list[TeamMemberSpec] = Field(default_factory=list)


class TeamUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    active: bool | None = None
    strategy: str | None = Field(default=None, pattern="^(least_loaded|round_robin)$")
    overflow_team_id: str | None = None
    sort_order: int | None = None
    expertise: list[str] | None = None
    departments: list[str] | None = None
    is_default_intake: bool | None = None
    members: list[TeamMemberSpec] | None = None


class TeamResponse(BaseModel):
    id: str
    key: str
    name: str
    description: str | None = None
    active: bool
    strategy: str
    overflow_team_id: str | None = None
    overflow_team_name: str | None = None
    sort_order: int
    is_default_intake: bool = False
    used_in: list[dict] = Field(default_factory=list)
    expertise: list[str] = Field(default_factory=list)
    departments: list[str] = Field(default_factory=list)
    members: list[TeamMemberResponse] = Field(default_factory=list)


# ---- promote --------------------------------------------------------------

class PromoteRequest(BaseModel):
    target: str = Field(pattern="^contract$")
    target_id: str


class PartyIn(BaseModel):
    name: str
    role: str = "counterparty"  # counterparty|adverse|related|our_side
    is_person: bool = False


class PartiesUpdate(BaseModel):
    parties: list[PartyIn] = Field(default_factory=list)


class RequestResponse(BaseModel):
    id: str
    ref: str
    source: str
    requester_user_id: str
    requester_name: str | None = None
    department: str | None = None
    counterparty_id: str | None = None
    legal_entity_id: str | None = None
    type_label: str
    subject: str | None = None
    description: str
    field_values: dict | None = None
    priority: str
    status: str
    stage: str
    work_status: str | None = None
    assigned_to_user_id: str | None = None
    assigned_to_label: str | None = None
    approval_gate_user_id: str | None = None
    sla_hours: int
    sla_status: str
    sla_pct: int
    submitted_at: str | None = None
    closed_at: str | None = None
    triaged_by_user_id: str | None = None
    triage_action: str | None = None
    ai_triage: dict | None = None
    gates: dict | None = None
    screening: dict | None = None
    parties: list[dict] = Field(default_factory=list)
    handoff_holder: str | None = None
    handoff_user_id: str | None = None
    contract_id: str | None = None
    contract_title: str | None = None
    contract_stage: str | None = None  # Contract.lifecycle_stage, same visibility as the title
    workflow: list[WorkflowStep] = Field(default_factory=list)
    created_at: str | None = None
    draftable_doc_type: str | None = None  # nda|msa|dpa|vendor|… — what "Approve & draft" makes
    draftable_doc_label: str | None = None
    # True when the request was filed with an API key (an external agent); the name
    # is that identity's registered name, null otherwise.
    filed_by_agent: bool = False
    filed_by_agent_name: str | None = None


class RequestCreateResponse(RequestResponse):
    # True when the idempotency_key matched an earlier filing and nothing new was made.
    idempotent_repeat: bool = False
    
class DraftContractResponse(RequestResponse):
    """The request after "Draft contract", plus the not-passing notice of the template it was drafted
    from (FR-47): None when the template passes, or when the contract was not drafted from a template."""

    template_notice: str | None = None


# ---- request activity ------------------------------------------------------

class ActivityItem(BaseModel):
    id: str
    at: datetime
    sentence: str
    who: str
    source: Literal["request", "contract"]
    tone: Literal["ai", "stage", "done", "plain"]
    system: bool


class RequestActivityResponse(BaseModel):
    items: list[ActivityItem]
    truncated: bool


# ---- counterparty files (only what the viewer may see) ----------------------

class CounterpartySummary(BaseModel):
    contracts: int
    active: int
    requests: int


class CounterpartyContractItem(BaseModel):
    id: str
    title: str
    contract_type: str | None
    stage: str
    value: float | None
    currency: str | None
    created_at: datetime
    ended: bool


class CounterpartyRequestItem(BaseModel):
    id: str
    ref: str
    type_label: str
    status: str
    date: datetime | None


class RequestCounterpartyResponse(BaseModel):
    name: str | None
    summary: CounterpartySummary
    note: str | None
    contracts: list[CounterpartyContractItem]
    requests: list[CounterpartyRequestItem]
    
