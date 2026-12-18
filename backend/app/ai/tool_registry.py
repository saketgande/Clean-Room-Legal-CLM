from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, EmailStr, Field

from app.ai.schemas import PortfolioFilter
from app.core.enums import AssistantToolCategory


class EmptyInput(BaseModel):
    pass


class ContractHandleInput(BaseModel):
    contract_handle: str | None = None
    contract_id: str | None = None


class ReadContractInput(ContractHandleInput):
    # Character offset to start reading from. Long contracts come back in
    # windows; when a result has_more, call again with its next_offset to
    # continue until you've read the whole document.
    offset: int = 0
    search: str | None = Field(default=None, min_length=1, description="text to find in the contract: returns up to 10 matches with the words around them instead of the text")


class FindInContractInput(ContractHandleInput):
    query: str = Field(min_length=1)


class ListContractVersionsInput(ContractHandleInput):
    pass


class CompareContractVersionsInput(ContractHandleInput):
    # People say "v6" and "v7": those are version_number. Two files of one contract can each have a v6,
    # so the exact version can also be named by id (the ids come from list_contract_versions).
    base_version_number: int | None = Field(default=None, ge=1, description="the older version, e.g. 6 for 'v6'. Leave out to use the version before the target")
    target_version_number: int | None = Field(default=None, ge=1, description="the newer version, e.g. 7 for 'v7'. Leave out to use the current version")
    base_version_id: str | None = Field(default=None, description="the older version by id, only when a number is ambiguous")
    target_version_id: str | None = Field(default=None, description="the newer version by id, only when a number is ambiguous")
    context_lines: int = Field(default=2, ge=0, le=10, description="unchanged lines to show around each change")
    # Long comparisons come back in windows: when a result has_more, call again with its next_offset.
    diff_offset: int = Field(default=0, ge=0)


class GenerateContractInput(BaseModel):
    title: str
    instructions: str
    user_chose_free_drafting: bool = Field(default=False, description="true only after the user said, in this chat, to draft it freely with AI instead of from the organization's template")


class DraftFromTemplateInput(BaseModel):
    doc_type: str = Field(pattern="^(nda|msa|consultancy|sow|vendor|saas|dpa)$", description="which of the organization's templates")
    counterparty: str = Field(min_length=2, description="the other party's name; ask the user if not given")
    effective_date: str | None = Field(default=None, description="YYYY-MM-DD; omit for today")
    fields: dict | None = Field(default=None, description="optional template answers, e.g. {'nda_kind': 'One-way', 'nda_term': ..., 'purpose': ...}")


class EditContractInput(ContractHandleInput):
    instructions: str


class RedraftContractInput(ContractHandleInput):
    instructions: str = ""


class PlaybookToolInput(ContractHandleInput):
    playbook_id: str
    playbook_version_id: str | None = None
    test_mode: bool = False


class BrainAskInput(ContractHandleInput):
    question: str = Field(min_length=3)
    query_scope: str = Field(default="contract", pattern="^(contract|portfolio)$")


class SignatureRecipientInput(BaseModel):
    name: str
    email: EmailStr
    role: str | None = None


class SignatureSendInput(ContractHandleInput):
    recipients: list[SignatureRecipientInput] = Field(min_length=1)
    override_lifecycle: bool = False


class ExtractObligationsInput(ContractHandleInput):
    pass


class TabularColumnInput(BaseModel):
    name: str
    prompt: str = Field(min_length=3)


class TabularReviewInput(BaseModel):
    name: str
    contract_handles: list[str] = Field(default_factory=list)
    contract_ids: list[str] = Field(default_factory=list)
    columns: list[TabularColumnInput] = Field(min_length=1)


class ReadTableCellsInput(BaseModel):
    tabular_review_id: str


class ExternalShareInput(ContractHandleInput):
    expires_in_days: int | None = Field(default=7, ge=1, le=365)
    passcode: str | None = Field(default=None, min_length=8)
    download_allowed: bool = False


class AttentionItemsInput(BaseModel):
    window_days: int = Field(default=7, ge=1, le=365)


class FindContractsInput(BaseModel):
    query: str = Field(min_length=1)


class ListObligationsInput(BaseModel):
    due_within_days: int | None = Field(default=None, ge=1, le=3650)
    group_by: str | None = Field(default=None)


class GenericToolOutput(BaseModel):
    result: dict = Field(default_factory=dict)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    category: str
    required_permission: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    confirmation_policy: str
    feature_flag: str | None
    exposed_session_types: set[str]
    idempotency_strategy: str
    enabled_by_default: bool = True
    # A tool that both reads and acts (list | accept, list | restore ...) decides per call:
    # "read" runs fresh with no card, "act" runs without a card but is never repeated by a
    # replay, "confirm" asks the user first. None = decided by category and policy alone.
    mode_for: Callable[[dict], str] | None = None
    # The permission an action needs on top of required_permission (accepting a suggestion
    # needs contract:redline where listing them needs only contract:read).
    permission_for: Callable[[dict], str | None] | None = None

    @property
    def requires_confirmation(self) -> bool:
        return self.confirmation_policy != "none"

    def mode(self, args: dict) -> str:
        if self.mode_for is not None:
            return self.mode_for(args)
        if self.category == AssistantToolCategory.READ_ONLY:
            return "read"
        return "confirm" if self.requires_confirmation else "act"

    def extra_permission(self, args: dict) -> str | None:
        return self.permission_for(args) if self.permission_for else None


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise RuntimeError(f"Duplicate assistant tool registered: {spec.name}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise KeyError(f"Unknown assistant tool: {name}") from exc

    def resolve(self, name: str, args: dict) -> tuple[ToolSpec, dict]:
        """The tool to run for a name a stored confirmation, an old conversation or an admin
        setting may still carry: an old name maps to the tool that took it over, with its
        arguments rewritten; a tool that was removed is refused in words."""
        if name in self._tools:
            return self._tools[name], args
        if name in LEGACY_TOOLS:
            new_name, rewrite = LEGACY_TOOLS[name]
            return self._tools[new_name], rewrite(dict(args or {}))
        if name in REMOVED_TOOLS:
            raise HTTPException(status.HTTP_410_GONE, f"The action '{name}' is no longer available in Ask Aegis.")
        raise KeyError(f"Unknown assistant tool: {name}")

    def all(self) -> list[ToolSpec]:
        return sorted(self._tools.values(), key=lambda spec: spec.name)

    def exposed_for_session_type(self, session_type: str) -> list[ToolSpec]:
        return [
            spec
            for spec in self.all()
            if session_type in spec.exposed_session_types or "*" in spec.exposed_session_types
        ]


tool_registry = ToolRegistry()


def _register(
    name: str,
    description: str,
    category: str,
    permission: str,
    input_model: type[BaseModel],
    *,
    confirmation_policy: str | None = None,
    feature_flag: str | None = None,
    session_types: set[str] | None = None,
    enabled_by_default: bool = True,
    mode_for: Callable[[dict], str] | None = None,
    permission_for: Callable[[dict], str | None] | None = None,
) -> None:
    # Safe by default: a tool that changes data or leaves the app asks the user
    # first. Contract, notice and email text reaches this loop, so a side effect
    # must never run on the model's say-so alone (a hidden instruction in a
    # document could otherwise trigger it). A tool opts out only by passing
    # confirmation_policy="none" explicitly, with the reason next to it.
    if confirmation_policy is None:
        confirmation_policy = "none" if category == AssistantToolCategory.READ_ONLY else "required"
    tool_registry.register(
        ToolSpec(
            name=name,
            description=description,
            category=category,
            required_permission=permission,
            input_model=input_model,
            output_model=GenericToolOutput,
            confirmation_policy=confirmation_policy,
            feature_flag=feature_flag,
            exposed_session_types=session_types or {"*"},
            idempotency_strategy=f"{name}:session:input_hash",
            enabled_by_default=enabled_by_default,
            mode_for=mode_for,
            permission_for=permission_for,
        )
    )


# ---- Intake + workflow-engine tools (let Ask Aegis run the whole flow) ----
class CreateIntakeRequestInput(BaseModel):
    type_label: str = Field(description="exactly one of the request types. To get a contract made: 'New agreement · NDA' | 'New agreement · Services (MSA)' | 'New agreement · Buying from a vendor' | 'New agreement · Software or SaaS' | 'New agreement · Consultancy' | 'New agreement · Selling to a customer' | 'New agreement · Something else', or 'Statement of Work Request', 'Data Processing Agreement Request', 'Amendment Request', 'Renewal Request', 'Termination Request', 'Novation Request'. Questions and other work: IP Question, Vendor Due Diligence, Contract Question, Legal Question — General, Other. Never invent a label such as 'Contract Review'.")
    subject: str | None = None
    description: str = Field(default="", description="what the requester needs, in their own words")
    department: str | None = Field(default=None, description="requesting business unit, asked of the user, e.g. Sales, Finance")
    counterparty: str | None = Field(default=None, description="the vendor or other party: never one of our own legal entities (find_party kind legal_entity). Ask the user; write 'not known' only if they said so")
    estimated_value: str | None = Field(default=None, description="the deal's commercial value (fees, price) with currency: never a liability cap or other limit (an NDA usually has no value). Ask the user; write 'not known' only if they said so")
    counterparty_jurisdiction: str | None = Field(default=None, description="only for a counterparty not yet in the register: where it is based. Ask the user")
    counterparty_email: str | None = Field(default=None, description="only for a counterparty not yet in the register: a contact email. Ask the user")
    needed_by: str | None = Field(default=None, description="the date it is needed by as YYYY-MM-DD, worked out from today's date (confirm it with the user); 'not known' only if they said so")
    priority: str = Field(default="Medium", pattern="^(Critical|High|Medium|Low)$")
    answers: dict | None = Field(default=None, description="the user's answers to get_request_form's form questions, keyed as it lists them, e.g. {'paper': 'Our template', 'nda_kind': 'Mutual', 'nda_term': '3 years', 'governing_law': 'India'}")
    field_values: dict | None = Field(default=None, description="other structured intake fields if known, e.g. {'draft_path':'custom'}")
    answers_confirmed: bool = Field(default=False, description="true only after the user has seen every answer in `answers`, the estimated value and the new counterparty's details, and said they are right")
    contract_id: str | None = Field(default=None, description="the contract this request is about, when the user uploaded it in this chat. Required on their paper: their document is what the request's workflow reviews")


class GetRequestFormInput(BaseModel):
    type_label: str = Field(description="the request type, exactly as create_intake_request's type_label lists them")
    counterparty: str | None = Field(default=None, description="the other party's name, if the user gave one: a party not in the register adds its questions")
    answers: dict | None = Field(default=None, description="answers already given, so questions that depend on them are worked out")


class UpdateIntakeRequestInput(BaseModel):
    request_id: str = Field(description="the intake request id or ref (e.g. 'REQ-4188')")
    answers: dict | None = Field(default=None, description="form answers to add or change, keyed as get_request_form lists them (e.g. {'paper': 'Our template', 'nda_kind': 'Mutual'}). Merged: answers not named stay as they are")
    missing_info_answers: dict | None = Field(default=None, description="answers to the request's missing_info items, keyed by the item's exact text as get_intake_request returned it")
    needed_by: str | None = Field(default=None, description="new needed-by date as YYYY-MM-DD")
    description: str | None = Field(default=None, description="replacement description; leave out to keep it")
    department: str | None = None
    priority: str | None = Field(default=None, pattern="^(Critical|High|Medium|Low)$")


class AddRequestCommentInput(BaseModel):
    request_id: str = Field(description="the intake request id or ref")
    body: str = Field(min_length=1, max_length=5000, description="the comment, in the user's words")


class IntakeRequestRef(BaseModel):
    request_id: str = Field(description="the intake request id or ref (e.g. 'REQ-4188')")


class StartIntakeWorkflowInput(BaseModel):
    request_id: str = Field(description="intake request id or ref")
    workflow_id: str | None = Field(default=None, description="workflow to run; omit to use the AI-suggested one")


class AdvanceIntakeWorkflowInput(BaseModel):
    request_id: str = Field(description="intake request id or ref")
    note: str | None = Field(default=None, description="optional note for the completed step")


class DecideApprovalInput(BaseModel):
    request_id: str = Field(description="intake request id or ref that has a pending approval")
    decision: str = Field(pattern="^(approve|reject)$")
    comment: str | None = None


class ReassignRequestInput(BaseModel):
    request_id: str = Field(description="intake request id or ref")
    assignee: str = Field(description="the person to assign it to — their name or email")


class SignatureLinkInput(BaseModel):
    request_id: str | None = Field(default=None, description="intake request id or ref")
    contract_id: str | None = Field(default=None, description="contract id (use instead of request_id)")


class AddCommentInput(BaseModel):
    contract_id: str
    body: str = Field(min_length=1)
    visibility: str = Field(default="internal", pattern="^(internal|shared)$")


class SendForNegotiationInput(BaseModel):
    request_id: str | None = Field(default=None, description="intake request id or ref")
    contract_id: str | None = Field(default=None, description="contract id (use instead of request_id)")
    party: str = Field(default="counterparty", pattern="^(counterparty|internal)$")
    team_id: str | None = Field(default=None, description="team to notify when party=internal")


class ListNoticesInput(BaseModel):
    status: str | None = Field(default=None, description="filter: draft, open, acknowledged, responded, escalated, closed, or overdue")
    overdue_only: bool = False


class NoticeRef(BaseModel):
    notice_id: str


class CompleteObligationInput(BaseModel):
    obligation_id: str


class ListRenewalsInput(BaseModel):
    limit: int = Field(default=25, ge=1, le=100)


class CompleteTaskInput(BaseModel):
    task_id: str


class SignatureStatusInput(BaseModel):
    request_id: str | None = Field(default=None, description="intake request id or ref")
    contract_id: str | None = Field(default=None, description="contract id (use instead of request_id)")


class AdvanceContractStageInput(BaseModel):
    contract_handle: str | None = Field(default=None, description="the contract's handle, e.g. contract-0 (the contract this chat is about)")
    request_id: str | None = Field(default=None, description="intake request id or ref")
    contract_id: str | None = Field(default=None, description="contract id (use instead of request_id)")
    to_stage: str = Field(description="intake, drafting, review, approval, signature, active or closed")
    reason: str | None = Field(default=None, description="why; required when pulling a contract back from Approval or Signature to Review")


class QueryContractsInput(PortfolioFilter):
    question: str = Field(
        min_length=3,
        description="The user's question in a few words; it names the table when the AI has to read the contracts.",
    )




# ---- Merged tools: one tool per job, an `action` (or mode) picks what it does ----
class FindRequestsInput(BaseModel):
    q: str | None = Field(default=None, description="words in the ref, subject or description")
    status: str | None = Field(default=None, description="only requests with this status, e.g. new, in_progress, needs_info, closed")
    assignee: str | None = Field(default=None, description="only requests owned by this person: name, email, or 'me'")
    mine: bool = Field(default=False, description="only the requests the user raised")
    limit: int = Field(default=25, ge=1, le=100)


class AssignRequestInput(BaseModel):
    request_id: str = Field(description="intake request id or ref")
    assignee: str = Field(description="the new owner's name or email, or 'me' to take it")


class RequestWorkflowInput(BaseModel):
    request_id: str = Field(description="intake request id or ref")
    action: Literal["list_options", "start", "advance", "return", "comment"] = Field(
        description="list_options: the workflows that could run on it (changes nothing); start: start one "
        "(omit workflow_id for the suggested one); advance: complete the current human step or re-check a "
        "pending approval/signature; return: send it back to the earlier step set for rework (note = why); "
        "comment: add a note to the current step")
    workflow_id: str | None = Field(default=None, description="for start: the workflow to run, from list_options")
    note: str | None = Field(default=None, description="for advance, return or comment")


class RequestTasksInput(BaseModel):
    action: Literal["add", "complete"]
    request_id: str | None = Field(default=None, description="for add: the intake request id or ref")
    title: str | None = Field(default=None, description="for add: what needs doing")
    description: str | None = None
    assignee: str | None = Field(default=None, description="for add: who does it (name, email or 'me')")
    task_id: str | None = Field(default=None, description="for complete: the task id")


class ContractVersionsInput(CompareContractVersionsInput):
    action: Literal["list", "compare", "restore"] = Field(
        description="list: every version; compare: what changed between two (base/target); restore: make an "
        "earlier version current again, as a new version")
    version_number: int | None = Field(default=None, ge=1, description="for restore: the version to bring back")
    version_id: str | None = Field(default=None, description="for restore: the version by id, only when a number is ambiguous")


class DraftContractInput(BaseModel):
    mode: Literal["template", "free"] = Field(description="template: the organization's own template; free: AI drafts freely here")
    doc_type: str | None = Field(default=None, pattern="^(nda|msa|consultancy|sow|vendor|saas|dpa)$", description="template: which template")
    counterparty: str | None = Field(default=None, description="template: the other party's name; ask the user if not given")
    effective_date: str | None = Field(default=None, description="template: YYYY-MM-DD; omit for today")
    fields: dict | None = Field(default=None, description="template: optional answers, e.g. {'nda_kind': 'One-way', 'nda_term': ..., 'purpose': ...}")
    title: str | None = Field(default=None, description="free: the contract's title")
    instructions: str | None = Field(default=None, description="free: what to draft")
    user_chose_free_drafting: bool = Field(default=False, description="free: true only after the user said, in this chat, to draft it freely with AI instead of from the organization's template")


class PlaybookReviewInput(PlaybookToolInput):
    playbook_id: str = Field(default="auto", description="'auto' (the playbook that matches this contract's type: use it unless the user named one), or a playbook's id or exact name")
    redline: bool = Field(default=False, description="true to also write the fixes as tracked changes (asks the user first)")


class ShareContractInput(ContractHandleInput):
    request_id: str | None = Field(default=None, description="intake request id or ref, for its contract")
    audience: Literal["counterparty", "internal"] = Field(default="counterparty", description="counterparty: an expiring share link to send them; internal: notify a team to review it")
    team_id: str | None = Field(default=None, description="internal: the team to notify")
    expires_in_days: int | None = Field(default=7, ge=1, le=365)
    download_allowed: bool = False
    passcode: str | None = Field(default=None, min_length=8)


class TabularReviewToolInput(BaseModel):
    action: Literal["create", "read"]
    name: str | None = Field(default=None, description="create: the table's name")
    contract_handles: list[str] = Field(default_factory=list)
    contract_ids: list[str] = Field(default_factory=list)
    columns: list[TabularColumnInput] = Field(default_factory=list, description="create: one question per column")
    tabular_review_id: str | None = Field(default=None, description="read: the table's id")


class MyWorkInput(BaseModel):
    window_days: int = Field(default=7, ge=1, le=365)
    kinds: list[Literal["attention", "approvals", "renewals", "tasks", "requests", "notices"]] | None = Field(
        default=None, description="only these sections; omit for all")


class ReviewSuggestionsInput(ContractHandleInput):
    action: Literal["list", "accept", "reject"] = "list"
    suggestion_id: str | None = Field(default=None, description="accept/reject: the suggestion id from list")
    comment: str | None = None


class ContractCommentsInput(ContractHandleInput):
    action: Literal["list", "add", "resolve"] = "list"
    body: str | None = Field(default=None, max_length=10000, description="add: the comment, in the user's words")
    visibility: Literal["internal", "shared"] = Field(default="internal", description="add: shared is visible to the counterparty")
    comment_id: str | None = Field(default=None, description="resolve: the comment id from list")
    include_resolved: bool = False


class UpdateObligationInput(BaseModel):
    obligation_id: str
    action: Literal["complete", "set_date"]
    due_date: date | None = Field(default=None, description="set_date: YYYY-MM-DD")


# ---- Phase 3: parties, approvals, renewals, notices, trademarks ----
class FindPartyInput(BaseModel):
    q: str = Field(default="", description="words in the name; empty lists them all")
    kind: Literal["counterparty", "legal_entity"] = Field(default="counterparty", description="counterparty: the other side; legal_entity: our own companies")
    include_inactive: bool = False


class SavePartyInput(BaseModel):
    action: Literal["add", "update"]
    kind: Literal["counterparty", "legal_entity"] = "counterparty"
    party_id: str | None = Field(default=None, description="update: the party's id from find_party")
    name: str | None = Field(default=None, description="add: required")
    jurisdiction: str | None = Field(default=None, description="where it is based; a new counterparty needs it")
    contact_email: str | None = Field(default=None, description="counterparty: a contact email; a new counterparty needs it")
    address: str | None = Field(default=None, description="counterparty: postal address")
    registered_address: str | None = Field(default=None, description="legal_entity: registered address")
    authorised_signatory: str | None = Field(default=None, description="legal_entity: who signs for it")
    aliases: list[str] | None = Field(default=None, description="legal_entity: other names it is served under")
    active: bool | None = Field(default=None, description="update: false to retire it")


class ApprovalChainInput(ContractHandleInput):
    request_id: str | None = Field(default=None, description="intake request id or ref (or give the contract)")
    action: Literal["view", "reassign"] = Field(default="view", description="view: who approves, in order, and where it stands; reassign: hand a pending step to someone else")
    approval_request_id: str | None = Field(default=None, description="reassign: the step's approval_request_id from view; omit for the step pending now")
    new_approver: str | None = Field(default=None, description="reassign: the new approver's name or email")
    kind: Literal["delegate", "escalate"] = Field(default="delegate", description="reassign: delegate to a peer, or escalate upward")


class DecideRenewalInput(ContractHandleInput):
    renewal_id: str | None = Field(default=None, description="the renewal's id (or give the contract)")
    action: Literal["recommend", "decide", "confirm_dates"] = Field(description="recommend: an AI suggestion with reasons, records nothing (one AI call); decide: record renew, terminate or renegotiate; confirm_dates: confirm the calculated dates or set your own")
    decision: Literal["renew", "terminate", "renegotiate"] | None = Field(default=None, description="decide: the decision. terminate also closes the contract")
    note: str | None = Field(default=None, max_length=2000, description="decide: why")
    expiration_date: date | None = Field(default=None, description="confirm_dates: the end date, YYYY-MM-DD; omit to confirm the one shown")
    notice_date: date | None = Field(default=None, description="confirm_dates: the last day to give notice, YYYY-MM-DD")
    no_end_date: bool = Field(default=False, description="confirm_dates: true when it runs until terminated")


class LogNoticeInput(BaseModel):
    direction: Literal["incoming", "outgoing"] = Field(description="incoming: a notice we received; outgoing: one we are sending")
    text: str | None = Field(default=None, max_length=200000, description="incoming: the notice's full text, as the user pasted it (files are uploaded on the Notices page)")
    received_via: Literal["courier", "process_server", "post", "email", "hand", "other"] | None = Field(default=None, description="incoming: how it arrived")
    received_on: date | None = Field(default=None, description="incoming: YYYY-MM-DD")
    served_on: date | None = Field(default=None, description="incoming: YYYY-MM-DD, if different")
    subject: str | None = Field(default=None, max_length=300, description="outgoing")
    counterparty_name: str | None = Field(default=None, max_length=300, description="outgoing: who it goes to")
    legal_entity: str | None = Field(default=None, description="outgoing: which of our entities sends it, by name or id (find_party kind legal_entity)")
    category: str | None = Field(default=None, description="outgoing: the notice category, by name, key or id")
    notice_date: date | None = Field(default=None, description="outgoing: YYYY-MM-DD")
    summary: str | None = Field(default=None, max_length=5000, description="outgoing")
    priority: Literal["Critical", "High", "Medium", "Low"] | None = None
    reply_by: date | None = Field(default=None, description="outgoing: when we expect their reply, YYYY-MM-DD")
    reply_title: str | None = Field(default=None, max_length=300, description="outgoing: what the reply deadline is for")


class NoticeActionInput(BaseModel):
    notice_id: str
    action: Literal["acknowledge", "reassign", "escalate", "not_ours", "legal_hold", "move_to_intake", "close", "mark_sent"]
    reason: str | None = Field(default=None, max_length=2000, description="escalate, not_ours (at least 3 characters); reassign: optional")
    note: str | None = Field(default=None, max_length=2000, description="move_to_intake, close: optional")
    owner: str | None = Field(default=None, description="reassign: the new owner's name or email, or 'me'")
    team_id: str | None = Field(default=None, description="reassign: optional team")
    sent_on: date | None = Field(default=None, description="mark_sent: YYYY-MM-DD")
    on: bool | None = Field(default=None, description="legal_hold: true to place, false to lift")


class NoticeDatesInput(BaseModel):
    notice_id: str
    action: Literal["list", "confirm_deadline", "replace_deadline", "cancel_deadline", "add_deadline", "add_hearing", "hearing_outcome"]
    deadline_id: str | None = Field(default=None, description="confirm/replace/cancel_deadline: from list")
    due_date: date | None = Field(default=None, description="replace_deadline, add_deadline: YYYY-MM-DD")
    title: str | None = Field(default=None, max_length=300, description="add_deadline: what is due")
    note: str | None = Field(default=None, max_length=2000, description="replace_deadline: why (required); hearing_outcome: optional")
    reason: str | None = Field(default=None, max_length=2000, description="cancel_deadline: why")
    hearing_id: str | None = Field(default=None, description="hearing_outcome: from list")
    hearing_date: date | None = Field(default=None, description="add_hearing: YYYY-MM-DD")
    purpose: str | None = Field(default=None, max_length=300, description="add_hearing")
    outcome: Literal["adjourned", "part_heard", "reserved", "not_reached", "order_passed", "decided", "other"] | None = None
    result: Literal["in_favour", "against", "partly", "neutral"] | None = Field(default=None, description="hearing_outcome: required for order_passed or decided")
    next_date: date | None = Field(default=None, description="hearing_outcome: the next hearing, YYYY-MM-DD")


class NoticeResponseInput(NoticeRef):
    action: Literal["draft", "record_response"] = Field(default="draft", description="draft: AI-draft a reply and save it on the notice; record_response: record the reply that was actually sent")
    summary: str | None = Field(default=None, max_length=10000, description="record_response: what was replied")
    responded_on: date | None = Field(default=None, description="record_response: YYYY-MM-DD")


class FindTrademarksInput(BaseModel):
    action: Literal["search", "get", "calendar", "at_risk", "stats"] = Field(default="search", description="search: marks by name; get: one mark; calendar: renewals due; at_risk: renewal pending or lapsed; stats: portfolio counts")
    q: str | None = Field(default=None, description="search: words in the mark's name")
    trademark_id: str | None = Field(default=None, description="get: the mark's id")


class FileTrademarkInput(BaseModel):
    name: str = Field(min_length=1, max_length=255, description="the mark")
    description: str | None = None
    trademark_type: Literal["word_mark", "device_mark", "combination", "sound", "collective"] = "word_mark"
    nice_class: str | None = Field(default=None, description="NICE class number, e.g. '9' (trademark_clearance classify_goods can suggest one)")
    goods_services: str | None = Field(default=None, description="what it will be used on")
    jurisdictions: list[str] = Field(default_factory=lambda: ["IN"], description="country codes, e.g. ['IN']")
    business_unit: str | None = Field(default=None, max_length=120)
    business_unit_spoc: str | None = Field(default=None, max_length=200, description="the business contact")


class TrademarkClearanceInput(BaseModel):
    action: Literal["similar", "explain_conflict", "classify_goods"] = Field(description="similar: search registers and our portfolio for marks like it; explain_conflict: why one result conflicts (one AI call); classify_goods: suggest the NICE class (one AI call)")
    mark: str = Field(min_length=1, max_length=255, description="the proposed mark")
    description: str | None = Field(default=None, max_length=2000, description="what it is used for")
    jurisdictions: list[str] = Field(default_factory=lambda: ["IN"])
    nice_class_hint: list[str] = Field(default_factory=list, description="similar: NICE classes to focus on")
    conflict_name: str | None = Field(default=None, description="explain_conflict: the conflicting mark from similar")
    source: str | None = Field(default=None, description="explain_conflict: where it was found (the source key from similar)")
    jurisdiction: str | None = None
    status: str | None = None
    match_score: float | None = Field(default=None, ge=0, le=1)


class SearchEverythingInput(BaseModel):
    q: str = Field(min_length=2, max_length=200, description="the name or words to find")
    kinds: list[Literal["requests", "contracts", "notices", "trademarks", "parties"]] | None = Field(default=None, description="only these modules; omit for all")
    limit: int = Field(default=5, ge=1, le=20, description="results per module")


class GetRelatedInput(BaseModel):
    kind: Literal["counterparty", "contract", "request", "notice", "trademark"]
    id: str = Field(min_length=1, description="its id (a request also by ref, a counterparty also by exact name)")
    depth: int = Field(default=1, ge=1, le=1, description="links one step away (the only depth supported)")


class LegalDashboardInput(BaseModel):
    period_days: int = Field(default=30, ge=1, le=365, description="window for request volumes and renewals coming up")
    team_id: str | None = Field(default=None, description="only this team's workload")


def _act(read: set[str], field: str = "action") -> Callable[[dict], str]:
    return lambda args: "read" if args.get(field) in read else "confirm"


def _needs(perm: str, actions: set[str], field: str = "action") -> Callable[[dict], str | None]:
    return lambda args: perm if args.get(field) in actions else None


_R, _M, _D, _X = (AssistantToolCategory.READ_ONLY, AssistantToolCategory.MUTATING,
                  AssistantToolCategory.DRAFT_OR_PROPOSE, AssistantToolCategory.EXTERNAL_ACTION)

# Intake requests
_register("get_request_form", "List every question to ask before raising a request of this type: subject, purpose, department, party, needed-by date, the form questions that decide the draft (e.g. for an NDA: whose paper, mutual or one-way, term, governing law) with their options, and a new counterparty's details. Call it BEFORE create_intake_request and ask the user all unanswered questions together in one message.", _R, "intake:create", GetRequestFormInput)
_register("create_intake_request", "Raise a new legal intake request. Call get_request_form first and ask the user every unanswered question in ONE message; pass the form answers in `answers` and the needed-by date as YYYY-MM-DD. The call is refused, with the full list of what is still missing, until they are given. Triage classifies it, assigns an owner, and starts the workflow set up for its type. The result has the request's link, owner and anything Legal still needs.", _M, "intake:create", CreateIntakeRequestInput)
_register("get_request", "Get an intake request's status, stage, owner (name and email), needed-by date, counterparty, department, the answers given, missing info, workflow and latest comments, with a link to open it. Accepts a ref like 'REQ-4188'.", _R, "intake:read", IntakeRequestRef)
_register("find_requests", "Find intake requests: the user's own, or (for the legal team) any they can see, by words, status or owner ('me' for their own queue). Each row has the ref, type, subject, status, stage, owner and link.", _R, "intake:create", FindRequestsInput)
_register("update_intake_request", "Add or change details on an intake request: form answers, answers to its missing info, needed-by date, description, department or priority. Answers are merged, never wiped. Re-checks what is missing and, once nothing is, starts the workflow set up for its type. Use it when the user answers a request's missing info; never say it was saved unless this returns updated. The person who raised the request may change its answers and description; department and priority need the legal team.", _M, "intake:create", UpdateIntakeRequestInput, confirmation_policy="required")
_register("add_request_comment", "Add an internal comment to an intake request (shown in the request's Comments). Use it for notes the user wants on record; a missing-info answer goes through update_intake_request instead.", _M, "intake:create", AddRequestCommentInput, confirmation_policy="required")
_register("draft_contract_from_request", "Draft the contract for an intake request from the organization's template, using the request's answers. Returns the contract and its link.", _M, "intake:read", IntakeRequestRef, confirmation_policy="required")
_register("request_workflow", "The governance workflow on an intake request: list_options shows the workflows that could run (changes nothing); start, advance, return (send back for rework, with why) and comment act on it.", _M, "intake:update", RequestWorkflowInput, confirmation_policy="required", mode_for=_act({"list_options"}))
_register("assign_request", "Give an intake request a new owner, by name or email, or 'me' to take it yourself.", _M, "intake:update", AssignRequestInput, confirmation_policy="required")
_register("request_tasks", "Add a task to an intake request, or mark a task done.", _M, "intake:update", RequestTasksInput, confirmation_policy="required")
_register("decide_approval", "Approve or reject the pending approval on an intake request.", _M, "approval:decide", DecideApprovalInput, confirmation_policy="required")

# Notices
_register("find_notices", "List the legal notices assigned to you (or all, for legal staff): ref, subject, status, owner, next deadline and court status. Optionally filter by status or overdue.", _R, "notice:assigned", ListNoticesInput)
_register("read_notice", "Read a legal notice's full details.", _R, "notice:assigned", NoticeRef)
_register("draft_notice_response", "A reply to a notice: draft has the AI write one and save it on the notice (replacing an earlier draft); record_response records the reply that was actually sent, with its date.", _M, "notice:assigned", NoticeResponseInput)
_register("log_notice", "Put a notice on the register: incoming is one we received, from its pasted text (it is then read for parties, dates and deadlines); outgoing is one we are sending (subject, counterparty, which of our entities sends it, category). A file is uploaded on the Notices page instead.", _M, "notice:create", LogNoticeInput)
_register("notice_action", "Act on a notice: acknowledge it, reassign it (owner), escalate it (reason), mark it not ours (reason), move it to a legal request, close it, mark an outgoing one sent (sent_on), or place or lift a legal hold (admins).", _M, "notice:assigned", NoticeActionInput, permission_for=_needs("admin_panel:access", {"legal_hold"}))
_register("notice_deadlines_and_hearings", "A notice's dates: list its deadlines and hearings (changes nothing); confirm, replace (new date and why) or cancel (why) a deadline; add a deadline; add a hearing; record a hearing's outcome.", _M, "notice:assigned", NoticeDatesInput, mode_for=_act({"list"}))

# Obligations and the user's own work
_register("list_obligations", "List obligations across the whole portfolio, optionally only those due within due_within_days, optionally grouped by counterparty. Use for 'what obligations are due in the next 30 days'. Read `summary` and `unread_contracts` before answering: an obligation with no date is not 'not due', and a contract whose obligations were not read has none on file, which is not the same as having none.", _R, "obligation:read", ListObligationsInput)
_register("update_obligation", "Mark a contract obligation completed, or set its due date.", _M, "obligation:update", UpdateObligationInput, confirmation_policy="required")
_register("extract_obligations", "Queue obligation extraction for a contract. It says so when the contract was already read or is already being read; do not report those as queued.", _M, "obligation:update", ExtractObligationsInput)
_register("my_work", "What needs the user within window_days: attention items (renewals, obligations due, obligations that need a date, contracts whose obligations were never read or could not be read, signatures in flight), approvals waiting on them, upcoming renewals, their open request tasks and assigned requests, and notice deadlines. Use for 'what needs my attention this week'.", _R, "contract:read", MyWorkInput)

# Finding and reading contracts
_register("find_contracts", "Find contracts by title or counterparty name and return matches with handles for further tool use. Use to resolve a contract the user named (e.g. 'the TechCorp MSA'). Shows at most 8 matches; total says how many matched. For 'which / how many contracts ...' use query_contracts.", _R, "contract:read", FindContractsInput)
_register(
    "query_contracts",
    "Answer EVERY 'which contracts ...' / 'how many contracts ...' / 'list contracts ...' question. It checks "
    "every contract the user can open (not a sample) and reports 'Checked N of M contracts' with the matches "
    "and the ones it could not check. Fill only the conditions the user stated: contract_types (as said, e.g. "
    "NDA, MSA), counterparty, governing_law (a place), stages, risk_bands, effective / expires (copy the "
    "user's year, dates, 'next N days/months', 'last N days' or a period such as this quarter into the date "
    "range; never work out dates yourself), value_min / value_max with the currency (a value needs one). "
    "Anything about what a contract SAYS (renews automatically, notice period, termination for convenience, "
    "liability cap, data protection ...) goes in `wording` as a yes/no question about ONE contract where YES "
    "is what the user wants, e.g. 'Does this contract renew automatically?'. Something a contract must NOT "
    "have ('no limitation of liability clause') goes in `lacks` as the presence question ('Does this contract "
    "have a limitation of liability clause?'), never in `wording`. The AI then reads each candidate contract "
    "(slower; costs per question; the result gives the estimate and progress); asking the same question again "
    "follows that reading at no new cost. The reader does not know today's date, so anything about today "
    "(a notice deadline this quarter) and anything no field or question can check goes in `not_checkable`, "
    "in the user's words. Set count_only for 'how many'. Then report the counts, the matches, the contracts "
    "that could not be checked, what was not checked and, when the AI read contracts, the cost estimate, "
    "exactly as returned.",
    # Read-only: with `wording` it reads candidate contracts into a table review (a new record, at a cost
    # the answer states), but it changes nothing anyone made and sends nothing.
    _R, "assistant:use", QueryContractsInput,
)
_register(
    "ask_contract_brain",
    "Answer a legal question about what contracts SAY, from the best-matching passages. It looks at "
    "a sample of passages, not every contract, so it cannot count or list contracts: for 'which / how "
    "many contracts ...' use query_contracts.",
    _R, "assistant:use", BrainAskInput,
)
_register("read_contract", "Read a contract's full text and metadata, or with `search` find text in it. Long contracts return in windows: if the result has_more is true, call again with next_offset to keep reading until you've seen the whole document before analysing it. It shows only the current version.", _R, "contract:read", ReadContractInput)
_register("get_contract_overview", "A contract at a glance: stage, risk band and what drives it, key terms (type, value, dates, governing law), parties, signers, the workflow's current and next step, what is still open before approval, and its stage history.", _R, "contract:read", ContractHandleInput)
_register(
    "contract_versions",
    "A contract's versions. list: number (the 'v6' people say), where it came from, whether it is current, earlier, "
    "or a proposal never applied. compare: line by line what changed ('+ ' added in the newer, '- ' removed from the "
    "older); 'compare v6 and v7' = base_version_number 6, target_version_number 7, none = previous vs current; while "
    "has_more is true call again with next_offset as diff_offset, and never summarise a partial comparison as the "
    "whole; if found is false give the user the reason and use the versions it lists. restore: make an earlier "
    "version current again (saved as a new version; asks the user first).",
    _M, "contract_file:read", ContractVersionsInput, confirmation_policy="required",
    mode_for=_act({"list", "compare"}), permission_for=_needs("contract_file:update", {"restore"}),
)

# Drafting, editing and review
_register("draft_contract", "Draft a new contract: mode template fills the organization's own template (NDA, MSA, consultancy, SOW, vendor, SaaS, DPA) and raises no request; mode free drafts it freely with AI, only after the user chose that in this chat. Ask which they want before calling.", _D, "contract:create", DraftContractInput)
_register(
    "edit_contract",
    "Create tracked-change edit suggestions for a contract from a natural-"
    "language instruction. Call this DIRECTLY whenever the user asks to "
    "remove, revise, change, shorten, lengthen, tighten, soften, add, or "
    "rewrite contract language — even if they did not name an exact section "
    "or quote the exact words. Pass their instruction as `instructions`; the "
    "skill locates the relevant clause itself. Do NOT interrogate the user "
    "with multiple clarifying questions (which section / what words / what "
    "goal) — make a reasonable interpretation and propose the edits; the "
    "user reviews and accepts/rejects each one. Ask a clarifying question "
    "only if the request is genuinely ambiguous (e.g. it could mean two "
    "opposite changes).",
    _M, "contract:redline", EditContractInput,
    confirmation_policy="required", feature_flag="feature.ai.edit_suggestions",
)
_register(
    "redraft_contract",
    "Rewrite an ENTIRE contract into a complete, professional, properly-"
    "structured agreement, saved as a NEW version that becomes the current "
    "document. Use this when the user asks to redraft/rewrite the whole "
    "contract, flesh out a thin or placeholder draft, or 'make it a proper "
    "contract with all the required sections/details' — i.e. a wholesale "
    "rewrite. This is the right tool when edit_contract cannot anchor edits "
    "because there is little existing language to quote. For small, targeted "
    "changes to specific existing clauses, use edit_contract instead. Pass any "
    "emphasis, party details, or requirements as `instructions`.",
    _M, "contract:redline", RedraftContractInput, confirmation_policy="required",
)
_register("list_playbooks", "List the org's playbooks and each playbook's versions (id, version number, status). Pass the contract: the playbook that matches it comes first, marked recommended. Only needed when the user wants to choose; playbook_review with playbook_id 'auto' already uses the matching one.", _R, "playbook:read", ContractHandleInput)
_register(
    "playbook_review",
    "Run a playbook against a contract and store its findings. With redline true it also writes the fixes as a "
    "tracked-change proposal (asks the user first). Needs a playbook_id (and optionally playbook_version_id): if "
    "the user has not chosen one, call list_playbooks and ask. For free-form redlines not tied to a playbook, use "
    "edit_contract.",
    _M, "playbook:run", PlaybookReviewInput,
    # A review without redline adds a new run for the user to read; it changes no existing record and sends
    # nothing. Turning findings into edits asks first.
    confirmation_policy="required",
    mode_for=lambda args: "confirm" if args.get("redline") else "act",
    permission_for=lambda args: "contract:redline" if args.get("redline") else None,
)
_register("review_suggestions", "The suggested changes on a contract that nobody has accepted or rejected yet: list (before and after wording, why, who made them), accept or reject one by its suggestion_id. Use list to answer what is still open before the contract can leave Review.", _M, "contract:read", ReviewSuggestionsInput, confirmation_policy="required", mode_for=_act({"list"}), permission_for=_needs("contract:redline", {"accept", "reject"}))
_register("contract_comments", "The discussion on a contract (its Comments tab): list the comments, add one (internal, or shared with the counterparty), or resolve one.", _M, "contract:read", ContractCommentsInput, confirmation_policy="required", mode_for=_act({"list"}), permission_for=_needs("contract:update", {"add", "resolve"}))
_register(
    "advance_contract_stage",
    "Move a contract to another lifecycle stage. To send it for approval use to_stage='approval': that "
    "completes the workflow's current review step and the workflow creates the approval chain. It needs a "
    "workflow waiting on a review step, and every suggested change accepted or rejected first; if either is "
    "missing it says so, so tell the user what is missing and where to fix it (Review tab, Lifecycle tab). "
    "Pulling a contract back to Review from Approval or Signature needs a reason. Approval to Signature and "
    "Signature to Active happen on their own when approval and signing finish. It never overrides a rule: "
    "sending a contract on with suggestions still open is done by the user in the Lifecycle tab. Call it as "
    "soon as the user asks for the move: the app shows its own Confirm / Cancel card before anything moves, "
    "so do not ask \"shall I go ahead?\" in the chat first.",
    _M, "contract:update", AdvanceContractStageInput, confirmation_policy="required",
)

# Sharing and signing
_register("share_contract", "Share a contract for negotiation: audience counterparty creates an expiring link to send them (their returned redline is recorded as the next round); audience internal notifies a team to review it.", _X, "contract_file:share", ShareContractInput, confirmation_policy="required")
_register("send_for_signature", "Send a contract to DocuSign for signature.", _X, "contract:sign", SignatureSendInput, confirmation_policy="required")
_register("signature_status", "Where a request's or contract's signature stands: status, each signer's status, and the link to review and sign it in the app.", _R, "contract:read", SignatureStatusInput)

# Tabular review
_register(
    "tabular_review",
    "A table of answers across contracts: create one (a column per question, over the contracts named), or read "
    "a table's generated cells by its id.",
    # Opt-out for create: a new table for the user to read; it changes no existing record.
    _M, "assistant:use", TabularReviewToolInput, confirmation_policy="none",
    mode_for=lambda args: "read" if args.get("action") == "read" else "act",
    permission_for=_needs("assistant:use_ai_tools", {"create"}),
)


# Parties
_register("find_party", "Look up counterparties (the other side) or our own legal entities by name: id, name, jurisdiction, contact details, whether still in use.", _R, "intake:create", FindPartyInput)
_register("save_party", "Add a counterparty (needs its jurisdiction and a contact email) or, for admins, add a legal entity or update either. Check find_party first: a name already on the register is refused.", _M, "intake:create", SavePartyInput,
          permission_for=lambda a: None if (a.get("action"), a.get("kind", "counterparty")) == ("add", "counterparty") else "admin_panel:access")

# Approvals and renewals
_register("get_approval_chain", "Who approves a request or contract, in order: each step's approver, status, due date and whether it is overdue (view, changes nothing); reassign hands the pending step to someone else (delegate or escalate), only for its approver.", _M, "contract:read", ApprovalChainInput, mode_for=_act({"view"}), permission_for=_needs("approval:decide", {"reassign"}))
_register("decide_renewal", "A contract's renewal: recommend gives an AI suggestion (renew, renegotiate or terminate) with reasons and records nothing; decide records the user's decision (terminate also closes the contract); confirm_dates confirms the calculated end and notice dates or sets the user's own.", _M, "contract:read", DecideRenewalInput, mode_for=_act({"recommend"}), permission_for=_needs("contract:renew", {"decide", "confirm_dates"}))

# Trademarks
_register("find_trademarks", "The trademark portfolio: search marks by name, get one mark (status, classes, jurisdictions, renewal, its clearance case), the renewal calendar, marks at risk (renewal pending or lapsed), or portfolio counts.", _R, "trademark:read", FindTrademarksInput)
_register("file_trademark_request", "File a new trademark: records the mark and opens its clearance case for the legal team (the same as the Trademarks intake form).", _M, "trademark:create", FileTrademarkInput)
_register("trademark_clearance", "Clearance checks on a proposed mark: similar searches the registers and our portfolio (searches that are not set up say so); explain_conflict explains one result; classify_goods suggests the NICE class. explain_conflict and classify_goods each make one AI call.", _R, "trademark:read", TrademarkClearanceInput,
          permission_for=lambda a: {"similar": "trademark:search", "explain_conflict": "trademark:search", "classify_goods": "trademark:create"}.get(a.get("action")))


# Across modules
_register("search_everything", "Find a name or words across requests, contracts, notices, trademarks and parties in one search: each hit has its kind, title, a short snippet, status and link. Modules the user cannot open are skipped and named.", _R, "assistant:use", SearchEverythingInput)
_register("get_related", "Everything linked to one counterparty, contract, request, notice or trademark, grouped by kind, each saying which link it came from (for example 'the request this contract was made for'). Linked contracts the user cannot open are only counted. not_tracked lists the links the app does not record yet.", _R, "assistant:use", GetRelatedInput)
_register("legal_dashboard", "For legal managers: open requests and SLA (on track, at risk, overdue, workload by person, volumes by type), notices due and overdue, obligations, renewals coming up, contracts by stage and trademark stats. Sections the user's access does not cover are listed as omitted.", _R, "intake:read", LegalDashboardInput)


def _rename(new: str, **fixed) -> tuple[str, Callable[[dict], dict]]:
    return new, lambda args: {**args, **fixed}


def _renamed_keys(new: str, keys: dict[str, str], **fixed) -> tuple[str, Callable[[dict], dict]]:
    return new, lambda args: {**{keys.get(k, k): v for k, v in args.items()}, **fixed}


# Old tool names a pending confirmation, a stored conversation or a skill prompt may still carry,
# and the tool (with arguments rewritten) that does that job now.
LEGACY_TOOLS: dict[str, tuple[str, Callable[[dict], dict]]] = {
    "get_intake_request": _rename("get_request"),
    "list_my_requests": _rename("find_requests", mine=True),
    "reassign_request": _rename("assign_request"),
    "complete_task": _rename("request_tasks", action="complete"),
    "start_intake_workflow": _rename("request_workflow", action="start"),
    "advance_intake_workflow": _rename("request_workflow", action="advance"),
    "get_contract_status": _rename("get_contract_overview"),
    "list_contract_suggestions": _rename("review_suggestions", action="list"),
    "add_contract_comment": _rename("contract_comments", action="add"),
    "complete_obligation": _rename("update_obligation", action="complete"),
    "list_notices": _rename("find_notices"),
    "find_in_contract": _renamed_keys("read_contract", {"query": "search"}),
    "list_contract_versions": _rename("contract_versions", action="list"),
    "compare_contract_versions": _rename("contract_versions", action="compare"),
    "draft_from_template": _rename("draft_contract", mode="template"),
    "generate_contract_docx": _rename("draft_contract", mode="free"),
    "run_playbook_review": _rename("playbook_review", redline=False),
    "redline_against_playbook": _rename("playbook_review", redline=True),
    "external_share": _rename("share_contract", audience="counterparty"),
    "send_for_negotiation": _renamed_keys("share_contract", {"party": "audience"}),
    "get_signature_status": _rename("signature_status"),
    "get_signature_link": _rename("signature_status"),
    "create_tabular_review": _rename("tabular_review", action="create"),
    "read_table_cells": _rename("tabular_review", action="read"),
    "my_attention_items": _rename("my_work", kinds=["attention"]),
    "list_my_approvals": _rename("my_work", kinds=["approvals"]),
    "list_renewals": _rename("my_work", kinds=["renewals"]),
}
# Taken out of Ask Aegis on purpose (the pages still do them): a confirmation minted before is refused.
REMOVED_TOOLS = frozenset({"list_workflows", "run_workflow", "create_workflow", "replicate_contract_version", "archive_contract"})
