import asyncio
import hashlib
import html
import json
import logging
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any

from fastapi import HTTPException, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.ai import legal_ops_tools as ops
from app.ai.confirmations import create_confirmation
from app.ai.models import AIConfirmation
from app.ai.redaction import redact_ai_payload
from app.ai.schemas import PortfolioFilter
from app.ai.tool_policy import is_tool_enabled
from app.ai.tool_registry import (
    AddCommentInput,
    AddRequestCommentInput,
    AdvanceContractStageInput,
    AdvanceIntakeWorkflowInput,
    AssignRequestInput,
    AttentionItemsInput,
    BrainAskInput,
    CompareContractVersionsInput,
    CompleteObligationInput,
    CompleteTaskInput,
    ContractCommentsInput,
    ContractHandleInput,
    ContractVersionsInput,
    CreateIntakeRequestInput,
    DecideApprovalInput,
    DraftContractInput,
    DraftFromTemplateInput,
    EditContractInput,
    ExternalShareInput,
    ExtractObligationsInput,
    FindContractsInput,
    FindInContractInput,
    FindRequestsInput,
    GenerateContractInput,
    IntakeRequestRef,
    ListContractVersionsInput,
    ListNoticesInput,
    ListObligationsInput,
    ListRenewalsInput,
    MyWorkInput,
    NoticeRef,
    PlaybookToolInput,
    QueryContractsInput,
    ReadContractInput,
    ReadTableCellsInput,
    ReassignRequestInput,
    RedraftContractInput,
    RequestTasksInput,
    RequestWorkflowInput,
    ReviewSuggestionsInput,
    SendForNegotiationInput,
    ShareContractInput,
    SignatureLinkInput,
    SignatureSendInput,
    SignatureStatusInput,
    StartIntakeWorkflowInput,
    TabularReviewInput,
    TabularReviewToolInput,
    UpdateIntakeRequestInput,
    UpdateObligationInput,
    tool_registry,
)
from app.approvals.models import ApprovalRequest
from app.approvals.service import ApprovalsService
from app.assistant.models import AssistantContractHandle, AssistantToolCall
from app.auth.models import User
from app.contract_brain.portfolio import (
    mark_search_partial,
    portfolio_result,
    reading_finished,
    run_portfolio_filter,
)
from app.contract_brain.retrieval import assemble_context
from app.contract_files.blocks import anchor_quote, block_by_id, split_blocks
from app.contract_files.models import (
    ContractEdit,
    ContractFile,
    ContractShare,
    ContractTextSnapshot,
    ContractVersion,
    StorageObject,
)
from app.contract_files.service import ContractFilesService
from app.contracts import version_compare
from app.contracts.access import accessible_contract_filter
from app.contracts.blanks import find_blanks
from app.contracts.lifecycle import ContractLifecycleService, open_redline_count
from app.contracts.models import Contract
from app.contracts.risk import contract_risk
from app.contracts.service import ContractService
from app.core.audit import write_audit_log, write_timeline_event
from app.core.database import utcnow
from app.core.enums import (
    AssistantToolCallStatus,
    ContractLifecycleStage,
    ContractVersionSource,
    ObligationStatus,
    ShareAccessMode,
    SignatureStatus,
    StorageBackend,
    TabularCellStatus,
)
from app.core.rbac import has_permission
from app.core.security import hash_password
from app.integrations.docusign import SignatureProvider, docusign_client
from app.integrations.resend import EmailSender, resend_client
from app.integrations.storage import StorageBackend as StorageBackendProtocol
from app.integrations.storage import storage_service
from app.jobs.models import JobRun
from app.jobs.service import JobsService
from app.obligations.models import Obligation
from app.playbooks.models import Playbook, PlaybookVersion
from app.playbooks.service import PlaybooksService, execute_playbook_run
from app.renewals.models import RenewalEvent
from app.signatures.models import SignatureRecipient, SignatureRequest
from app.signatures.service import SignaturesService
from app.tabular_review.models import TabularReview, TabularReviewCell, TabularReviewColumn
from app.tabular_review.service import dispatch_cells

# query_contracts waits this long for the AI to read the candidate contracts, then answers with
# what is decided so far; the reading carries on in the worker and the table keeps filling.
QUERY_WAIT_SECONDS = 90
QUERY_POLL_SECONDS = 3
QUERY_LIST_LIMIT = 50


def _as(model: type[BaseModel], data: dict[str, Any]) -> Any:
    """One action of a merged tool, as the input model its handler always took. A field that action
    needs and the call left out is a 422 in words, not a crash."""
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        missing = ", ".join(str(e["loc"][0]) for e in exc.errors() if e.get("loc"))
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"This action needs: {missing or 'more details'}.") from exc


def _draft_problem(db: Session, payload: Any, user: User) -> str | None:
    """Why draft_contract cannot run as asked, before the card is shown."""
    if payload.mode == "template":
        if not payload.doc_type or not (payload.counterparty or "").strip():
            return "Template drafting needs doc_type (nda, msa, consultancy, sow, vendor, saas or dpa) and the counterparty's name."
        return None
    from app.ai.tool_policy import is_flag_enabled
    from app.intake.chat_filing import DRAFT_CHOICE_REFUSAL

    if not payload.user_chose_free_drafting:
        return DRAFT_CHOICE_REFUSAL
    if not (payload.title or "").strip() or not (payload.instructions or "").strip():
        return "Free drafting needs the contract's title and instructions saying what to draft."
    if not is_flag_enabled(db, org_id=user.org_id, key="feature.ai.docx_generation", default=True):
        return "Free AI drafting is switched off for this organization; draft from the template instead."
    return None


def _case_facts(db: Session, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Case state, risk, department, next hearing and last outcome for notices, in one query, from the
    same expressions the Cases page uses (never recomputed here)."""
    from app.notices import case_status
    from app.notices.court.models import CourtCase
    from app.notices.models import Notice, NoticeHearing

    if not ids:
        return {}
    today = case_status.local_today()
    nxt = (select(func.min(NoticeHearing.hearing_date)).where(
        NoticeHearing.notice_id == Notice.id, NoticeHearing.hearing_date >= today,
        or_(NoticeHearing.outcome.is_(None), NoticeHearing.outcome != "moved")).scalar_subquery())
    rows = db.execute(
        select(Notice.id, case_status.status_expr(today), case_status.court_data_stale_expr(),
               Notice.department, Notice.risk, nxt, case_status.last_outcome_expr())
        .select_from(Notice).outerjoin(CourtCase, CourtCase.id == Notice.court_case_id)
        .where(Notice.id.in_(ids)))
    return {r[0]: {"case_state": r[1], "court_data_stale": bool(r[2]), "department": r[3], "risk": r[4],
                   "next_hearing": r[5], "last_outcome": r[6]} for r in rows}


def _notice_brief(n: Any, facts: dict[str, Any] | None = None) -> dict[str, Any]:
    """The plain fields the model can use; ids stay out except the notice id other tools take."""
    nd, c = n.next_deadline, n.court
    return {
        "notice_id": n.id, "ref": n.ref, "subject": n.subject, "status": n.status,
        "owner": n.owner.name if n.owner else None,
        "next_deadline": {"due_date": nd.due_date, "source": nd.source_label, "days_to_due": nd.days_to_due,
                          "needs_confirmation": nd.needs_confirmation} if nd else None,
        "court_status": c.status if c else None,
        # where the case stands, as the Cases page computes it; `court_status` above is the court's own word
        **(facts or {"case_state": None, "court_data_stale": None, "department": None, "risk": None,
                     "next_hearing": None, "last_outcome": None}),
    }


class ToolRuntime:
    """Stateless singleton: `db` is always passed per method call, never
    stored. Part of the DI migration (see backend/DI_MIGRATION.md) — this
    constructor accepts the integration clients this file used to import and
    call as bare module singletons (`docusign_client`, `resend_client`,
    `storage_service`), defaulting to those same singletons unchanged."""

    def __init__(
        self,
        *,
        docusign: SignatureProvider | None = None,
        storage: StorageBackendProtocol | None = None,
        resend: EmailSender | None = None,
    ):
        self.docusign = docusign or docusign_client
        self.storage = storage or storage_service
        self.resend = resend or resend_client

    async def execute(
        self,
        db: Session,
        *,
        tool_name: str,
        tool_input: dict[str, Any],
        user: User,
        session_id: str,
        assistant_run_id: str | None = None,
        provider_tool_use_id: str | None = None,
        provider_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        spec, tool_input = tool_registry.resolve(tool_name, tool_input)
        tool_name = spec.name
        if not has_permission(user.permission_values, spec.required_permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {spec.required_permission}")
        # F-04: hard gate covering the race where an admin disables a tool after it was
        # advertised to Claude but before this call ran. No RUNNING row is created.
        if not is_tool_enabled(db, org_id=user.org_id, spec=spec):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"AI tool is disabled: {tool_name}")
        validated_input = spec.input_model.model_validate(tool_input)
        validated_args = validated_input.model_dump(mode="json")
        # Before any card: the action's own permission (accept needs contract:redline where list does not).
        extra = spec.extra_permission(validated_args)
        if extra and not has_permission(user.permission_values, extra):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {extra}")
        mode = spec.mode(validated_args)
        if tool_name == "create_intake_request":
            from app.intake.chat_filing import filing_problem

            # Before the confirmation card, and everything at once: the model reads this and asks the user
            # all of it in one message, instead of filing a guess or asking in one round per check.
            problem = filing_problem(db, user, validated_args)
            if problem:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
        if tool_name == "update_intake_request":
            # Refused before the card too: a needed-by in words or an answer that is not an option.
            problem = self._update_problem(db, payload=validated_input, user=user)
            if problem:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
        if tool_name == "draft_contract":
            problem = _draft_problem(db, validated_input, user)
            if problem:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
        # A stage move is the same call only while the contract is in the same state.
        # The same words after it has moved again are a new request, so replaying the
        # first answer would claim a move that never happened. Planning it here also
        # refuses a move that can't happen BEFORE the user is asked to confirm it.
        key_args, card = validated_args, None
        if tool_name == "advance_contract_stage":
            plan = self._plan_stage_move(db, payload=validated_input, user=user, session_id=session_id)
            key_args = {**validated_args, "_from": plan.from_stage, "_to": plan.to_stage, "_via": plan.via}
            card = plan.card()
        idempotency_key = _idempotency_key(tool_name, session_id, key_args)
        replay = self._replayed_call(
            db, spec=spec, mode=mode, org_id=user.org_id, session_id=session_id, idempotency_key=idempotency_key
        )
        if replay is not None:
            return replay
        call = AssistantToolCall(
            org_id=user.org_id,
            session_id=session_id,
            assistant_run_id=assistant_run_id,
            provider_tool_use_id=provider_tool_use_id,
            tool_name=tool_name,
            category=spec.category,
            # Scrub PII (emails, long digit runs, oversized text) before persisting
            # the tool arguments. The idempotency key is hashed from the *raw* args
            # so redaction never weakens dedup.
            arguments=redact_ai_payload(validated_args),
            status=AssistantToolCallStatus.RUNNING,
            confirmation_required=mode == "confirm",
            idempotency_key=idempotency_key,
            output_schema_name=spec.output_model.__name__,
            started_at=utcnow(),
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(call)
        db.flush()
        if mode == "confirm":
            confirmation = create_confirmation(
                db,
                org_id=user.org_id,
                user_id=user.id,
                session_id=session_id,
                assistant_run_id=assistant_run_id or "",
                tool_call=call,
                tool_input=validated_input.model_dump(mode="json"),
                policy={
                    "confirmation_policy": spec.confirmation_policy,
                    "category": spec.category,
                    **({"card": card} if card else {}),
                },
                provider_state=provider_state,
            )
            db.flush()
            return {
                "confirmation_required": True,
                "tool_call_id": call.id,
                "confirmation_id": confirmation.id,
                # What the card says, in words, when the raw arguments are only ids.
                **({"details": card} if card else {}),
            }

        try:
            result = await self._execute_validated(
                db,
                tool_name=tool_name,
                payload=validated_input,
                user=user,
                session_id=session_id,
            )
            # Persist a scrubbed copy of the result; return the unredacted result
            # to the caller (it drives the live conversation / streamed events).
            call.result = redact_ai_payload(result)
            call.status = AssistantToolCallStatus.SUCCEEDED
            call.finished_at = utcnow()
            db.flush()
            return result
        except Exception as exc:
            call.status = AssistantToolCallStatus.FAILED
            call.error_message = str(exc)
            call.finished_at = utcnow()
            try:
                db.flush()
            except Exception:
                db.rollback()
            raise

    def _replayed_call(
        self, db: Session, *, spec, mode: str, org_id: str, session_id: str, idempotency_key: str
    ) -> dict[str, Any] | None:
        """A side-effecting tool call replayed with identical arguments in the same
        session (a retry, a reconnect, the model repeating itself) must not act
        twice: hand back what the first call produced. Read-only tools always run
        fresh so repeated questions see current data."""
        from datetime import timedelta

        from app.core.enums import AIConfirmationStatus

        # A read (query_contracts included: a repeat follows the reading already under way and
        # sees what has finished since) always runs fresh.
        if mode == "read":
            return None
        prior = db.scalar(
            select(AssistantToolCall)
            .where(
                AssistantToolCall.org_id == org_id,
                AssistantToolCall.session_id == session_id,
                AssistantToolCall.idempotency_key == idempotency_key,
                AssistantToolCall.status.notin_(
                    [AssistantToolCallStatus.FAILED, AssistantToolCallStatus.REJECTED]
                ),
                AssistantToolCall.created_at >= utcnow() - timedelta(minutes=10),
            )
            .order_by(AssistantToolCall.created_at.desc())
            .limit(1)
        )
        if prior is None:
            return None
        if prior.status == AssistantToolCallStatus.SUCCEEDED:
            if spec.name == "extract_obligations":
                # What the first call queued has since finished, failed or been cancelled: a repeat must be asked
                # again (and hear "already read", "already running", or restart it), not be told "queued" a second time.
                return None
            return prior.result or {}
        if prior.status == AssistantToolCallStatus.CONFIRMATION_REQUIRED:
            pending = db.scalar(
                select(AIConfirmation).where(
                    AIConfirmation.tool_call_id == prior.id,
                    AIConfirmation.status == AIConfirmationStatus.PENDING,
                )
            )
            if pending is None:
                return None  # that confirmation expired or was decided: allow a fresh call
            return {"confirmation_required": True, "tool_call_id": prior.id, "confirmation_id": pending.id}
        raise HTTPException(status.HTTP_409_CONFLICT, "This action is already in progress.")

    async def execute_confirmed(
        self,
        db: Session,
        *,
        confirmation: AIConfirmation,
        user: User,
    ) -> dict[str, Any]:
        call = db.scalar(
            select(AssistantToolCall)
            .where(AssistantToolCall.id == confirmation.tool_call_id)
            .with_for_update()
        )
        if call is None or call.org_id != user.org_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tool call not found")
        # A confirmation minted under an old tool name runs as the tool that took that job over.
        try:
            spec, tool_input = tool_registry.resolve(call.tool_name, confirmation.tool_input)
        except HTTPException as exc:  # a tool taken out of Ask Aegis since the card was shown
            call.status = AssistantToolCallStatus.FAILED
            call.error_message = str(exc.detail)
            call.finished_at = utcnow()
            db.flush()
            raise
        if not has_permission(user.permission_values, spec.required_permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {spec.required_permission}")
        validated_input = spec.input_model.model_validate(tool_input)
        extra = spec.extra_permission(validated_input.model_dump(mode="json"))
        if extra and not has_permission(user.permission_values, extra):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {extra}")
        # F-04: re-gate on resume. A confirmation may have been minted while the tool was
        # enabled, then disabled before the user confirmed. Without this, the confirm/resume
        # path runs a now-disabled tool (and the flagged tools are exactly the confirm-required
        # ones). Mark the call terminal so it is not left dangling.
        if not is_tool_enabled(db, org_id=user.org_id, spec=spec):
            call.status = AssistantToolCallStatus.FAILED
            call.error_message = f"AI tool is disabled: {call.tool_name}"
            call.finished_at = utcnow()
            call.updated_by_user_id = user.id
            db.flush()
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"AI tool is disabled: {call.tool_name}")
        if call.status != AssistantToolCallStatus.CONFIRMED:
            raise HTTPException(status.HTTP_409_CONFLICT, "Tool call is not confirmed")
        call.status = AssistantToolCallStatus.RUNNING
        call.started_at = call.started_at or utcnow()
        # Audit actor: stamp who confirmed this action and the confirmation it ran
        # under, so a confirm-required (mutating/external) tool call is attributable.
        call.confirmation_id = confirmation.id
        call.confirmed_by_user_id = user.id
        try:
            result = await self._execute_validated(
                db,
                tool_name=spec.name,
                payload=validated_input,
                user=user,
                session_id=call.session_id,
            )
            # Persist a scrubbed copy of the result; return the unredacted result
            # to the caller (it drives the live conversation / streamed events).
            call.result = redact_ai_payload(result)
            call.status = AssistantToolCallStatus.SUCCEEDED
            call.finished_at = utcnow()
            call.updated_by_user_id = user.id
            db.flush()
            return result
        except Exception as exc:
            call.status = AssistantToolCallStatus.FAILED
            call.error_message = str(exc)
            call.finished_at = utcnow()
            call.updated_by_user_id = user.id
            try:
                db.flush()
            except Exception:
                db.rollback()
            raise

    async def _execute_validated(
        self,
        db: Session,
        *,
        tool_name: str,
        payload: Any,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        kw = {"payload": payload, "user": user}
        ks = {**kw, "session_id": session_id}
        # Contracts
        if tool_name == "read_contract":
            if payload.search:
                return self._find_in_contract(db, **ks | {"payload": _as(FindInContractInput, {
                    **payload.model_dump(include={"contract_handle", "contract_id"}), "query": payload.search})})
            return self._read_contract(db, **ks)
        if tool_name == "get_contract_overview":
            return self._get_contract_overview(db, **ks)
        if tool_name == "contract_versions":
            return self._contract_versions(db, **ks)
        if tool_name == "find_contracts":
            return self._find_contracts(db, **ks)
        if tool_name == "query_contracts":
            return await self._query_contracts(db, **ks)
        if tool_name == "ask_contract_brain":
            return await self._ask_contract_brain(db, **ks)
        if tool_name == "draft_contract":
            return await self._draft_contract(db, **kw)
        if tool_name == "edit_contract":
            return await self._edit_contract(db, **ks)
        if tool_name == "redraft_contract":
            return await self._redraft_contract(db, **ks)
        if tool_name == "list_playbooks":
            return self._list_playbooks(db, **ks)
        if tool_name == "playbook_review":
            return await self._run_playbook_review(db, **ks, create_redline=payload.redline)
        if tool_name == "review_suggestions":
            return self._review_suggestions(db, **ks)
        if tool_name == "contract_comments":
            return self._contract_comments(db, **ks)
        if tool_name == "advance_contract_stage":
            return await self._advance_contract_stage(db, **ks)
        if tool_name == "share_contract":
            return self._share_contract(db, **ks)
        if tool_name == "send_for_signature":
            return await self._send_for_signature(db, **ks)
        if tool_name == "signature_status":
            return {**self._get_signature_status(db, **kw), **self._get_signature_link(db, **kw)}
        if tool_name == "tabular_review":
            return self._tabular_review(db, **ks)
        # Obligations and the user's own work
        if tool_name == "list_obligations":
            return self._list_obligations(db, **kw)
        if tool_name == "update_obligation":
            return self._update_obligation(db, **kw)
        if tool_name == "extract_obligations":
            return self._extract_obligations(db, **ks)
        if tool_name == "my_work":
            return self._my_work(db, **kw)
        # Intake requests
        if tool_name == "create_intake_request":
            # These call the AI synchronously; run them off the event loop.
            return await run_in_threadpool(self._create_intake_request, db, **kw)
        if tool_name == "get_request":
            return self._get_intake_request(db, **kw)
        if tool_name == "find_requests":
            return self._find_requests(db, **kw)
        if tool_name == "get_request_form":
            from app.intake.chat_filing import request_form

            return request_form(db, user, type_label=payload.type_label, counterparty=payload.counterparty,
                                answers=payload.answers)
        if tool_name == "update_intake_request":
            # Re-triage calls the AI synchronously; run it off the event loop.
            return await run_in_threadpool(self._update_intake_request, db, **kw)
        if tool_name == "add_request_comment":
            return self._add_request_comment(db, **kw)
        if tool_name == "draft_contract_from_request":
            return await self._draft_contract_from_request(db, **kw)
        if tool_name == "request_workflow":
            return await self._request_workflow(db, **kw)
        if tool_name == "assign_request":
            return self._reassign_request(db, **kw)
        if tool_name == "request_tasks":
            return self._request_tasks(db, **kw)
        if tool_name == "decide_approval":
            return await self._decide_approval(db, **kw)
        # Notices
        if tool_name == "find_notices":
            return self._list_notices(db, **kw)
        if tool_name == "read_notice":
            return self._read_notice(db, **kw)
        if tool_name == "draft_notice_response":
            # The draft calls the AI synchronously; run it off the event loop.
            return await run_in_threadpool(ops.notice_response, db, **kw)
        if tool_name == "log_notice":
            return await ops.log_notice(db, **kw)
        if tool_name == "notice_action":
            return ops.notice_action(self, db, **kw)
        if tool_name == "notice_deadlines_and_hearings":
            return ops.notice_dates(db, **kw)
        # Parties, approvals, renewals, trademarks
        if tool_name == "find_party":
            return ops.find_party(db, **kw)
        if tool_name == "save_party":
            return ops.save_party(db, user=user, **payload.model_dump())
        if tool_name == "get_approval_chain":
            return await ops.approval_chain(self, db, **ks)
        if tool_name == "decide_renewal":
            return await ops.decide_renewal(self, db, **ks)
        if tool_name == "find_trademarks":
            return ops.find_trademarks(db, **kw)
        if tool_name == "file_trademark_request":
            return ops.file_trademark(db, **kw)
        if tool_name == "trademark_clearance":
            return await ops.trademark_clearance(db, **kw)
        if tool_name == "search_everything":
            return ops.search_everything(db, **kw)
        if tool_name == "get_related":
            return ops.get_related(db, **kw)
        if tool_name == "legal_dashboard":
            return ops.legal_dashboard(db, **kw)
        return {"status": "feature_not_enabled", "tool": tool_name}

    # ---- Intake + workflow-engine handlers --------------------------------

    def _resolve_request(self, db: Session, ref_or_id: str, user: User):
        from app.intake.models import IntakeRequest

        q = (ref_or_id or "").strip()
        req = None
        if q:
            req = db.scalar(select(IntakeRequest).where(
                IntakeRequest.org_id == user.org_id, IntakeRequest.ref == q))
            if req is None:
                req = db.scalar(select(IntakeRequest).where(
                    IntakeRequest.org_id == user.org_id, IntakeRequest.id == q))
        if req is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Intake request '{ref_or_id}' not found")
        return req

    def _latest_run(self, db: Session, request_id: str):
        from app.workflows.models import WorkflowRun

        return db.scalar(select(WorkflowRun).where(
            WorkflowRun.request_id == request_id).order_by(WorkflowRun.created_at.desc()))

    def _request_summary(self, req, run=None, *, db: Session | None = None, user: User | None = None) -> dict[str, Any]:
        at = req.ai_triage or {}
        u = at.get("understanding") or {}
        fv = req.field_values or {}
        out: dict[str, Any] = {
            "id": req.id, "ref": req.ref, "type": req.type_label, "subject": req.subject,
            "status": req.status, "stage": req.stage, "priority": req.priority,
            "owner_user_id": req.assigned_to_user_id,
            "needs_info": at.get("needs_info"), "missing_info": u.get("missing_info") or [],
            "suggested_workflow": (at.get("flow_suggestion") or {}).get("flow_name"),
            # The page the user opens: the chat must not invent a link.
            "link": f"/intake?open={req.id}",
        }
        if db is not None:
            from app.intake.models import IntakeTeam, IntakeTeamMember

            owner = db.get(User, req.assigned_to_user_id) if req.assigned_to_user_id else None
            team = db.scalar(select(IntakeTeam.name).join(IntakeTeamMember, IntakeTeamMember.team_id == IntakeTeam.id)
                             .where(IntakeTeam.org_id == req.org_id, IntakeTeamMember.user_id == owner.id,
                                    IntakeTeamMember.active.is_(True)).limit(1)) if owner else None
            out |= {
                "owner": ({"name": owner.full_name or owner.email, "email": owner.email,
                           **({"team": team} if team else {})} if owner else None),
                "needed_by": fv.get("needed_by"),
                "counterparty": fv.get("counterparty"),
                "department": req.department or fv.get("department"),
                "description": req.description,
                "legal_response_due": (req.submitted_at + timedelta(hours=req.sla_hours)).isoformat()
                if req.submitted_at and req.sla_hours else None,
                # What the requester answered; ids and internal keys are not answers.
                "answers": {k: v for k, v in fv.items() if not str(k).startswith("_")
                            and not str(k).endswith("_id") and k not in ("request_form", "missing_info_answers")},
                "missing_info_answers": fv.get("missing_info_answers") or {},
            }
            if user is not None:
                from app.intake.service import IntakeService

                out["latest_comments"] = [
                    {"author": c["author"], "body": c["body"], "at": c["created_at"].isoformat()}
                    for c in IntakeService(db).list_comments(actor=user, request_id=req.id, limit=5)]
        if run is not None:
            steps = run.steps or []
            cur = steps[run.current_index] if 0 <= run.current_index < len(steps) else None
            out["workflow"] = {
                "name": run.flow_name, "status": run.status,
                "current_step": (cur.get("name") if cur else None),
                "current_step_type": (cur.get("type") if cur else None),
                "contract_id": run.contract_id,
            }
            if db is not None and cur is not None:
                from app.workflows.models import WorkflowStepRun

                sr = db.scalar(select(WorkflowStepRun).where(WorkflowStepRun.flow_run_id == run.id,
                                                             WorkflowStepRun.idx == run.current_index))
                if sr is not None:
                    out["workflow"].update(current_step_status=sr.status, current_step_note=sr.note)
            if run.status == "running":
                # REQ-10408: the chat said the AI review "will auto-advance"; it went to a person.
                out["workflow_note"] = ("The current step has not finished: say it is under way. Never say what it "
                                        "will decide or that it will advance on its own.")
        elif db is not None:
            out["workflow"] = None
            out["workflow_note"] = ("No workflow has started: it starts once nothing is missing, if one is set up for "
                                    "this type; otherwise a person on the legal team picks one.")
        return out

    def _resolve_checked(self, db: Session, ref_or_id: str, user: User):
        """The request, if this user may open it (staff, or the person who filed it)."""
        from app.intake.service import IntakeService

        return IntakeService(db).get_request(user=user, request_id=self._resolve_request(db, ref_or_id, user).id)

    def _create_intake_request(self, db: Session, *, payload: CreateIntakeRequestInput, user: User) -> dict[str, Any]:
        from app.intake.chat_filing import (
            canonical_label,
            details_block,
            implied_form,
            known_fields,
            normalise_answers,
            register_lookup,
        )
        from app.intake.schemas import RequestCreate
        from app.intake.service import IntakeService

        label = canonical_label(payload.type_label) or payload.type_label
        party, _ = register_lookup(db, user, payload.counterparty)
        if party is None and known_fields(counterparty=payload.counterparty, estimated_value=None):
            # The same path as save_party: the register's own validation, audit and timeline rows.
            party = {"id": ops.save_party(db, user=user, action="add", kind="counterparty", name=payload.counterparty,
                                          jurisdiction=payload.counterparty_jurisdiction,
                                          contact_email=payload.counterparty_email)["party_id"]}
        answers, _ = normalise_answers(label, payload.answers)
        _, kind = implied_form(label)
        needed = (payload.needed_by or "").strip()
        rc = RequestCreate(
            type_label=label, subject=payload.subject,
            description=(payload.description or "") + details_block(
                counterparty=payload.counterparty, estimated_value=payload.estimated_value, needed_by=payload.needed_by),
            department=payload.department,
            priority=payload.priority, source="copilot",
            # No request_form on purpose: that would demand every wizard field. The answers sit under the
            # form's own keys, so triage, drafting and the "Used for" workflow read them as a form's.
            field_values={**known_fields(counterparty=payload.counterparty, estimated_value=payload.estimated_value),
                          **({"counterparty_id": party["id"]} if party else {}),
                          **({"agreement_type": kind} if kind else {}),
                          **({"needed_by": needed} if needed and needed.lower() != "not known" else {}),
                          **answers,
                          **(payload.field_values or {})} or None,
        )
        svc = IntakeService(db)
        result = svc.create_request(actor=user, payload=rc, contract_id=payload.contract_id)
        req = svc.get_request(user=user, request_id=result["id"])
        return {"created": True, **self._request_summary(req, self._latest_run(db, req.id), db=db)}

    def _get_intake_request(self, db: Session, *, payload: IntakeRequestRef, user: User) -> dict[str, Any]:
        req = self._resolve_checked(db, payload.request_id, user)
        return self._request_summary(req, self._latest_run(db, req.id), db=db, user=user)

    @staticmethod
    def _is_legal_team(user: User) -> bool:
        from app.core.access import is_org_admin

        return is_org_admin(user) or has_permission(user.permission_values, "intake:update")

    def _update_forbidden(self, req, *, payload: UpdateIntakeRequestInput, user: User) -> str | None:
        """Why this user may not make this change, or None. The requester answers their own request
        (decided 2026-12-08); routing (department, priority) stays with the legal team."""
        if self._is_legal_team(user):
            return None
        if req.requester_user_id != user.id:
            return ("This user cannot change that request: only the person who raised it or the legal team can. "
                    "Tell the user; do not retry.")
        if payload.department is not None or payload.priority is not None:
            return ("The person who raised a request can change its answers and description, not its department "
                    "or priority: leave those out, or tell the user to ask the legal team.")
        return None

    def _update_problem(self, db: Session, *, payload: UpdateIntakeRequestInput, user: User) -> str | None:
        from app.intake.chat_filing import date_problem, normalise_answers

        req = self._resolve_checked(db, payload.request_id, user)
        forbidden = self._update_forbidden(req, payload=payload, user=user)
        if forbidden:
            return forbidden
        _, bad = normalise_answers(req.type_label, payload.answers)
        bad += [p for p in [date_problem(payload.needed_by)] if p]
        if not any(v not in (None, {}, "") for v in (payload.answers, payload.missing_info_answers, payload.needed_by,
                                                     payload.description, payload.department, payload.priority)):
            bad.append("there is nothing to change: pass the answers the user gave")
        return ("Do not update yet. Fix: " + "; ".join(bad) + ". Then call update_intake_request again.") if bad else None

    def _update_intake_request(self, db: Session, *, payload: UpdateIntakeRequestInput, user: User) -> dict[str, Any]:
        from app.core import screen_access
        from app.intake.chat_filing import implied_form, normalise_answers
        from app.intake.schemas import RequestUpdate
        from app.intake.service import IntakeService

        req = self._resolve_checked(db, payload.request_id, user)
        forbidden = self._update_forbidden(req, payload=payload, user=user)  # again: rights may have changed
        if forbidden:
            raise HTTPException(status.HTTP_403_FORBIDDEN, forbidden)
        legal = self._is_legal_team(user)
        if legal:
            screen_access.assert_screen_level(db, user=user, screen_code="intake", min_level="EDIT")  # as PATCH
        before = dict(req.field_values or {})
        missing_before = ((req.ai_triage or {}).get("understanding") or {}).get("missing_info") or []
        answers, _ = normalise_answers(req.type_label, payload.answers)
        _, kind = implied_form(req.type_label)
        extra = {**answers, **({"agreement_type": kind} if kind and not before.get("agreement_type") else {}),
                 **({"needed_by": payload.needed_by.strip()} if payload.needed_by else {})}
        svc = IntakeService(db)
        if extra or payload.missing_info_answers or payload.description is not None:
            svc.answer_request(actor=user, request_id=req.id, field_values=extra,
                               missing_info_answers=payload.missing_info_answers, description=payload.description)
        if legal and (payload.department is not None or payload.priority is not None):
            svc.update_request(actor=user, request_id=req.id, payload=RequestUpdate(
                department=payload.department, priority=payload.priority))
        req = svc.get_request(user=user, request_id=req.id)
        after = req.field_values or {}
        changed = sorted(k for k in set(after) | set(before) if after.get(k) != before.get(k))
        changed += [a for a in ("description", "department", "priority") if getattr(payload, a) is not None]
        summary = self._request_summary(req, self._latest_run(db, req.id), db=db)
        return {"updated": True, "changed": changed, "missing_info_before": missing_before, **summary}

    def _add_request_comment(self, db: Session, *, payload: AddRequestCommentInput, user: User) -> dict[str, Any]:
        from app.intake.service import IntakeService

        req = self._resolve_checked(db, payload.request_id, user)
        c = IntakeService(db).add_comment(actor=user, request_id=req.id, body=payload.body)
        return {"saved": True, "comment_id": c["id"], "ref": req.ref, "id": req.id, "link": f"/intake?open={req.id}"}

    async def _draft_contract_from_request(self, db: Session, *, payload: IntakeRequestRef, user: User) -> dict[str, Any]:
        from app.core import screen_access
        from app.intake.drafting import DraftingService, template_notice_of
        from app.intake.service import IntakeService

        req = self._resolve_checked(db, payload.request_id, user)
        screen_access.assert_screen_level(db, user=user, screen_code="intake", min_level="EDIT")  # as the route
        if IntakeService(db).contract_hidden_from(user, req):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Contract not found")
        contract = await DraftingService(db).draft_contract_for_request(actor=user, request=req)
        return {"drafted": True, "contract_id": contract.id, "title": contract.title, "ref": req.ref, "id": req.id,
                "link": f"/contracts/{contract.id}", "template_notice": template_notice_of(contract)}

    async def _start_intake_workflow(self, db: Session, *, payload: StartIntakeWorkflowInput, user: User) -> dict[str, Any]:
        from app.workflows.models import Workflow
        from app.workflows.service import WorkflowService

        req = self._resolve_request(db, payload.request_id, user)
        if req.contract_id:
            ContractService(db).get_contract_for_user(contract_id=req.contract_id, user=user)
        flow = None
        if payload.workflow_id:
            flow = db.get(Workflow, payload.workflow_id)
            if flow is None or flow.org_id != user.org_id:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found")
        run = await WorkflowService(db).start_flow(actor=user, request=req, flow=flow)
        db.commit()
        return {"started": True, **self._request_summary(req, run)}

    async def _advance_intake_workflow(self, db: Session, *, payload: AdvanceIntakeWorkflowInput, user: User) -> dict[str, Any]:
        from app.workflows.service import WorkflowService

        workflow_service = WorkflowService(db)
        req = self._resolve_request(db, payload.request_id, user)
        run = self._latest_run(db, req.id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No workflow is running on this request")
        if run.contract_id:
            ContractService(db).get_contract_for_user(contract_id=run.contract_id, user=user)
        steps = run.steps or []
        cur = steps[run.current_index] if 0 <= run.current_index < len(steps) else None
        ctype = cur.get("type") if cur else None
        if ctype in ("approval", "signature"):
            run = await workflow_service.refresh_run(run=run, actor=user)
        else:
            workflow_service.complete_human_step(run=run, actor=user, note=payload.note)
            run = await workflow_service.advance_run(run=run, actor=user)
        db.commit()
        return {"advanced": True, **self._request_summary(req, run)}

    async def _decide_approval(self, db: Session, *, payload: DecideApprovalInput, user: User) -> dict[str, Any]:
        from app.approvals.models import ApprovalRequest
        from app.core.enums import ApprovalStatus

        req = self._resolve_request(db, payload.request_id, user)
        approval = db.scalar(
            select(ApprovalRequest)
            .where(ApprovalRequest.intake_request_id == req.id, ApprovalRequest.status == ApprovalStatus.PENDING)
            .order_by(ApprovalRequest.created_at.asc())
        )
        if approval is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No pending approval on this request")
        updated = await ApprovalsService(db).decide_in_app(user=user, approval=approval, decision=payload.decision, comment=payload.comment)
        db.commit()
        return {"decided": payload.decision, "request_ref": req.ref, "approval_status": updated.status}

    def _reassign_request(self, db: Session, *, payload: AssignRequestInput | ReassignRequestInput, user: User) -> dict[str, Any]:
        from app.intake.schemas import TriageActionRequest
        from app.intake.service import IntakeService

        target = self._find_user(db, payload.assignee, user)
        req = self._resolve_request(db, payload.request_id, user)
        IntakeService(db).record_triage_action(actor=user, request_id=req.id,
                             payload=TriageActionRequest(action="reassigned", assignee_user_id=target.id))
        db.commit()
        return {"reassigned": True, "request_ref": req.ref, "owner": target.full_name or target.email}

    def _resolve_contract_id(self, db: Session, *, request_id, contract_id, user: User) -> str:
        if contract_id:
            ContractService(db).get_contract_for_user(contract_id=contract_id, user=user)
            return contract_id
        if request_id:
            req = self._resolve_request(db, request_id, user)
            cid = req.contract_id
            if not cid:
                run = self._latest_run(db, req.id)
                cid = run.contract_id if run else None
            if cid:
                # Same row-level gate as the contract_id branch: reaching a contract
                # through its intake request must not bypass walls or clearance.
                ContractService(db).get_contract_for_user(contract_id=cid, user=user)
                return cid
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No contract is linked to that request yet")

    def _get_signature_link(self, db: Session, *, payload: SignatureLinkInput, user: User) -> dict[str, Any]:
        cid = self._resolve_contract_id(db, request_id=payload.request_id, contract_id=payload.contract_id, user=user)
        contract = ContractService(db).get_contract_for_user(contract_id=cid, user=user)
        return {
            "contract_id": cid, "title": contract.title, "stage": contract.lifecycle_stage,
            "sign_link": f"/contracts/{cid}",
            "note": "Open this link to review and sign the contract in the app.",
        }

    def _add_contract_comment(self, db: Session, *, payload: AddCommentInput, user: User) -> dict[str, Any]:
        from app.contracts.comments_service import ContractCommentService

        contract = ContractService(db).get_contract_for_user(contract_id=payload.contract_id, user=user)
        ContractCommentService(db).create_comment(contract=contract, user=user, body=payload.body, visibility=payload.visibility)
        db.commit()
        return {"added": True, "contract_id": payload.contract_id, "visibility": payload.visibility}

    def _send_for_negotiation(self, db: Session, *, payload: SendForNegotiationInput, user: User) -> dict[str, Any]:
        cid = self._resolve_contract_id(db, request_id=payload.request_id, contract_id=payload.contract_id, user=user)
        contract = ContractService(db).get_contract_for_user(contract_id=cid, user=user)
        if payload.party == "internal":
            if not payload.team_id:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "team_id is required for internal negotiation")
            from app.intake.models import IntakeTeam, IntakeTeamMember
            from app.notifications.models import Notification

            team = db.get(IntakeTeam, payload.team_id)
            if team is None or team.org_id != user.org_id:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Team not found")
            members = db.scalars(select(IntakeTeamMember).where(
                IntakeTeamMember.team_id == team.id, IntakeTeamMember.active.is_(True))).all()
            for m in members:
                db.add(Notification(
                    org_id=user.org_id, user_id=m.user_id, channel="in_app",
                    event_type="contract.negotiation_review",
                    subject=f"Negotiation review requested — {contract.title}",
                    body=f'Please review and redline "{contract.title}".', status="sent",
                    created_by_user_id=user.id, updated_by_user_id=user.id))
            db.commit()
            return {"sent": "internal", "team": team.name, "notified": len(members)}
        # counterparty → external share link
        import secrets

        from app.contract_files.models import ContractShare
        from app.contract_files.routes import _hash_secret
        from app.core.enums import ShareAccessMode

        token = secrets.token_urlsafe(32)
        share = ContractShare(
            org_id=user.org_id, contract_id=cid,
            contract_version_id=contract.current_authoritative_version_id,
            token_hash=_hash_secret(token), access_mode=ShareAccessMode.VIEW_ONLY,
            created_by_user_id=user.id, updated_by_user_id=user.id,
        )
        db.add(share)
        db.commit()
        return {"sent": "counterparty", "share_link": f"/s/{token}",
                "note": "Send this link to the counterparty; their returned redline is recorded as the next round."}

    def _list_notices(self, db: Session, *, payload: ListNoticesInput, user: User) -> dict[str, Any]:
        from datetime import timedelta

        from app.core.database import utcnow
        from app.notices import schemas as ns
        from app.notices.service import NoticesService

        overdue = payload.overdue_only or payload.status == "overdue"
        status = None if payload.status in (None, "overdue") else payload.status
        if status and status not in ns.NoticeStatusLit.__args__:
            return {"count": 0, "total": 0, "notices": [], "note": f"Unknown status '{status}'."}
        params = ns.NoticeListParams(
            tab="closed" if status == "closed" else "open", status=status, page_size=200,
            deadline_to=utcnow().date() - timedelta(days=1) if overdue else None,
        )
        res = NoticesService(db).list_notices(user, params)
        facts = _case_facts(db, [n.id for n in res.items[:25]])
        return {"count": min(len(res.items), 25), "total": res.total,
                "notices": [_notice_brief(n, facts.get(n.id)) for n in res.items[:25]]}

    def _complete_obligation(self, db: Session, *, payload: CompleteObligationInput, user: User) -> dict[str, Any]:
        from app.obligations.models import Obligation

        ob = db.get(Obligation, payload.obligation_id)
        if ob is None or ob.org_id != user.org_id or ob.deleted_at is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Obligation not found")
        # Same gate as POST /obligations/{id}/complete: a walled contract's duties
        # can't be closed from chat.
        ContractService(db).get_contract_for_user(contract_id=ob.contract_id, user=user, edit=True)
        from app.obligations.service import ObligationsService

        # Through the service (it commits), not complete_and_schedule_next, so chat
        # writes the same obligation.completed audit row the page does.
        done = ObligationsService(db).complete_obligation(ob=ob, current_user=user)
        return {"completed": True, "obligation_id": ob.id, "status": done["status"]}

    def _list_renewals(self, db: Session, *, payload: ListRenewalsInput, user: User) -> dict[str, Any]:
        from app.renewals.models import RenewalEvent

        found = (
            select(RenewalEvent)
            .join(Contract, Contract.id == RenewalEvent.contract_id)
            # Same gate as GET /renewals: an ethical wall must hide the renewal from chat too.
            .where(
                RenewalEvent.org_id == user.org_id,
                Contract.deleted_at.is_(None),
                accessible_contract_filter(user),
            )
        )
        rows = db.scalars(found.order_by(RenewalEvent.renewal_window_starts_at.asc()).limit(payload.limit)).all()
        total = db.scalar(select(func.count()).select_from(found.subquery())) or 0
        out = [{
            "id": r.id, "contract_id": r.contract_id, "decision": r.decision,
            "window_starts": (r.renewal_window_starts_at.isoformat() if r.renewal_window_starts_at else None),
        } for r in rows]
        return {"count": len(out), "total": total, "renewals": out}

    def _list_my_requests(self, db: Session, *, user: User) -> dict[str, Any]:
        from app.intake.models import IntakeRequest

        rows = db.scalars(
            select(IntakeRequest)
            .where(IntakeRequest.org_id == user.org_id, IntakeRequest.requester_user_id == user.id)
            .order_by(IntakeRequest.created_at.desc())
        ).all()
        return {"count": len(rows), "requests": [{
            "ref": r.ref, "type": r.type_label, "subject": r.subject,
            "status": r.status, "stage": r.stage,
        } for r in rows[:25]]}

    def _complete_task(self, db: Session, *, payload: CompleteTaskInput, user: User) -> dict[str, Any]:
        from app.intake.schemas import TaskUpdateReq
        from app.intake.service import IntakeService

        IntakeService(db).update_task(actor=user, task_id=payload.task_id, payload=TaskUpdateReq(status="done"))
        db.commit()
        return {"completed": True, "task_id": payload.task_id}

    def _get_signature_status(self, db: Session, *, payload: SignatureStatusInput, user: User) -> dict[str, Any]:
        from app.signatures.models import SignatureRecipient, SignatureRequest

        cid = self._resolve_contract_id(db, request_id=payload.request_id, contract_id=payload.contract_id, user=user)
        sig = db.scalar(
            select(SignatureRequest).where(SignatureRequest.contract_id == cid)
            .order_by(SignatureRequest.created_at.desc())
        )
        if sig is None:
            return {"contract_id": cid, "signature": None,
                    "note": "No signature request yet — send it for signature first."}
        recips = db.scalars(select(SignatureRecipient).where(SignatureRecipient.signature_request_id == sig.id)).all()
        return {"contract_id": cid, "status": sig.status,
                "recipients": [{"name": r.name, "status": r.status} for r in recips]}

    def _resolve_stage_contract(
        self, db: Session, *, payload: AdvanceContractStageInput, user: User, session_id: str
    ) -> Contract:
        """The contract a stage move is about: the one named (handle or id), the one
        behind a request, or else the one this chat is about."""
        if payload.contract_handle or payload.contract_id:
            return self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        if payload.request_id:
            cid = self._resolve_contract_id(db, request_id=payload.request_id, contract_id=None, user=user)
            return ContractService(db).get_contract_for_user(contract_id=cid, user=user)
        handles = db.scalars(
            select(AssistantContractHandle).where(
                AssistantContractHandle.org_id == user.org_id,
                AssistantContractHandle.session_id == session_id,
            )
        ).all()
        if len(handles) == 1:
            return ContractService(db).get_contract_for_user(contract_id=handles[0].contract_id, user=user)
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Say which contract to move: this chat isn't about exactly one contract.",
        )

    def _plan_stage_move(self, db: Session, *, payload: AdvanceContractStageInput, user: User, session_id: str):
        from app.contracts.stage_moves import plan_stage_move
        from app.workflows.service import WorkflowService

        contract = self._resolve_stage_contract(db, payload=payload, user=user, session_id=session_id)
        return plan_stage_move(
            db, contract=contract, to_stage=payload.to_stage, reason=payload.reason, actor=user,
            workflow_service=WorkflowService(db),
        )

    async def _advance_contract_stage(
        self, db: Session, *, payload: AdvanceContractStageInput, user: User, session_id: str
    ) -> dict[str, Any]:
        from app.contracts.stage_moves import execute_stage_move, plan_stage_move
        from app.workflows.service import WorkflowService

        contract = self._resolve_stage_contract(db, payload=payload, user=user, session_id=session_id)
        workflows = WorkflowService(db)
        # Plan again: the contract may have moved since the user was asked.
        plan = plan_stage_move(
            db, contract=contract, to_stage=payload.to_stage, reason=payload.reason, actor=user,
            workflow_service=workflows,
        )
        result = await execute_stage_move(
            db, contract=contract, plan=plan, actor=user, workflow_service=workflows,
            lifecycle_service=ContractLifecycleService(db),
        )
        db.commit()
        return result

    def _list_contract_suggestions(
        self, db: Session, *, payload: ContractHandleInput, user: User, session_id: str
    ) -> dict[str, Any]:
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        edits = db.scalars(
            select(ContractEdit)
            .where(ContractEdit.contract_id == contract.id, ContractEdit.status == "proposed")
            .order_by(ContractEdit.created_at.asc())
            .limit(25)
        ).all()
        total = open_redline_count(db, contract.id)

        def _cut(text: str | None, n: int = 300) -> str | None:
            return text if text is None or len(text) <= n else text[: n - 1] + "…"

        def _origin(edit: ContractEdit) -> str:
            entries = [c for c in (edit.citation or []) if isinstance(c, dict)]
            kinds = {c.get("type") for c in entries}
            if "playbook_deviation" in kinds or "playbook_run" in kinds:
                return "playbook"
            return "chat" if "assistant_edit_version" in kinds else "manual"

        return {
            "contract_id": contract.id,
            "title": contract.title,
            "lifecycle_stage": contract.lifecycle_stage,
            "open_suggestions": total,
            "suggestions": [
                {
                    "suggestion_id": e.id,
                    "type": e.edit_type,
                    "original": _cut(e.original_text),
                    "replacement": _cut(e.replacement_text),
                    "why": _cut(e.rationale),
                    "made_by": _origin(e),
                    "for_current_version": e.contract_version_id == contract.current_authoritative_version_id,
                }
                for e in edits
            ],
            "shown": len(edits),
        }

    def _list_my_approvals(self, db: Session, *, user: User) -> dict[str, Any]:
        from app.approvals.models import ApprovalRequest
        from app.core.enums import ApprovalStatus

        rows = db.scalars(
            select(ApprovalRequest).where(
                ApprovalRequest.org_id == user.org_id,
                ApprovalRequest.status == ApprovalStatus.PENDING,
                ApprovalRequest.approver_user_id == user.id,
            ).order_by(ApprovalRequest.created_at.asc())
        ).all()
        return {"count": len(rows), "approvals": [{
            "id": a.id, "contract_id": a.contract_id, "intake_request_id": a.intake_request_id,
        } for a in rows[:25]]}

    def _read_notice(self, db: Session, *, payload: NoticeRef, user: User) -> dict[str, Any]:
        from app.notices.service import NoticesService

        d = NoticesService(db).get_detail(user, payload.notice_id)
        return {**_notice_brief(d, _case_facts(db, [d.id]).get(d.id)), "direction": d.direction, "counterparty": d.counterparty_name,
                "summary": d.summary, "notice_date": d.notice_date, "served_on": d.served_on,
                "parties": [p.model_dump() for p in d.parties], "court_reference": d.court_reference.model_dump(),
                "deadlines": [x.model_dump(mode="json") for x in d.deadlines], "draft_reply": d.draft_reply}

    def _read_contract(
        self,
        db: Session,
        *,
        payload: ReadContractInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        version = db.get(ContractVersion, contract.current_authoritative_version_id) if contract.current_authoritative_version_id else None
        snapshot = db.get(ContractTextSnapshot, version.text_snapshot_id) if version and version.text_snapshot_id else None
        # Serve the contract in windows so long documents can be read in full
        # across calls, instead of silently cutting off at the first ~1.5k words.
        text = snapshot.text if snapshot else ""
        total = len(text)
        window = 24000
        start = max(0, min(payload.offset or 0, total))
        chunk = text[start : start + window]
        next_offset = start + window if start + window < total else None
        return {
            "contract_id": contract.id,
            "title": contract.title,
            "lifecycle_stage": contract.lifecycle_stage,
            "text_snapshot_id": snapshot.id if snapshot else None,
            "text": chunk,
            "char_offset": start,
            "chars_returned": len(chunk),
            "total_chars": total,
            "has_more": next_offset is not None,
            "next_offset": next_offset,
        }

    def _find_in_contract(
        self,
        db: Session,
        *,
        payload: FindInContractInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        version = db.get(ContractVersion, contract.current_authoritative_version_id) if contract.current_authoritative_version_id else None
        snapshot = db.get(ContractTextSnapshot, version.text_snapshot_id) if version and version.text_snapshot_id else None
        text = snapshot.text if snapshot else ""
        matches = []
        lower_text = text.lower()
        query = payload.query.lower()
        start = lower_text.find(query)
        while start >= 0 and len(matches) < 10:
            end = start + len(query)
            excerpt_start = max(0, start - 160)
            excerpt_end = min(len(text), end + 160)
            matches.append({"start_char": start, "end_char": end, "excerpt": text[excerpt_start:excerpt_end]})
            start = lower_text.find(query, end)
        return {"contract_id": contract.id, "query": payload.query, "matches": matches}

    def _list_contract_versions(
        self, db: Session, *, payload: ListContractVersionsInput, user: User, session_id: str
    ) -> dict[str, Any]:
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        return version_compare.list_versions(db, contract)

    def _compare_contract_versions(
        self, db: Session, *, payload: CompareContractVersionsInput, user: User, session_id: str
    ) -> dict[str, Any]:
        """What changed between two versions, as lines starting '+ ' (added in the newer one), '- ' (removed
        from the older one) or two spaces (unchanged, kept only near a change). A comparison that cannot be
        made comes back as found false with the reason, not as an error, so the assistant can say why."""
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        base, target, lookup, problem = version_compare.resolve_pair(
            db,
            contract,
            base_number=payload.base_version_number,
            target_number=payload.target_version_number,
            base_id=payload.base_version_id,
            target_id=payload.target_version_id,
        )
        if problem is not None:
            return problem
        diff = ContractService(db).compute_version_diff(
            contract=contract, base_version_id=base.id, target_version_id=target.id, context=payload.context_lines
        )
        lines = [version_compare.format_line(line) for line in diff["lines"]]
        chunk, next_offset = version_compare.window(lines, payload.diff_offset)
        return {
            "found": True,
            "contract_id": contract.id,
            "title": contract.title,
            "base": lookup.describe(base),
            "target": lookup.describe(target),
            "lines_added": diff["added"],
            "lines_removed": diff["removed"],
            "identical": diff["added"] == 0 and diff["removed"] == 0,
            "diff_truncated": diff["truncated"],
            "diff": chunk,
            "diff_offset": max(0, payload.diff_offset),
            "total_diff_lines": len(lines),
            "has_more": next_offset is not None,
            "next_offset": next_offset,
            "note": (
                "A line-by-line comparison of the extracted text, so a reworded sentence shows as one line removed "
                "and one added. Lines marked '… N unchanged lines …' were left out because nothing changed there. "
                + (
                    "The comparison was cut off at its size limit: later changes may be missing, so say so. "
                    if diff["truncated"]
                    else ""
                )
            ).strip(),
        }

    # --- Spec A: read-only portfolio tools ---
    def _my_attention_items(self, db: Session, *, payload: AttentionItemsInput, user: User) -> dict[str, Any]:
        today = utcnow().date()
        window_end = today + timedelta(days=payload.window_days)
        org = user.org_id
        contracts = {
            c.id: c
            for c in db.scalars(
                select(Contract).where(
                    Contract.org_id == org, Contract.deleted_at.is_(None), accessible_contract_filter(user)
                )
            ).all()
        }
        accessible_ids = set(contracts)
        if not accessible_ids:
            return {"window_days": payload.window_days, "count": 0, "total": 0, "items": []}

        def _title(cid: str) -> str:
            c = contracts.get(cid)
            return c.title if c else "Contract"

        def _urgency(days: int | None) -> str:
            if days is None:
                return "medium"
            if days < 0:
                return "overdue"
            if days <= 2:
                return "high"
            return "medium"

        items: list[dict[str, Any]] = []
        # Renewals: notice/expiry inside the window and not yet decided
        for r in db.scalars(
            select(RenewalEvent).where(
                RenewalEvent.org_id == org,
                RenewalEvent.contract_id.in_(accessible_ids),
            )
        ).all():
            target = r.notice_date or r.expiration_date
            if target and today <= target <= window_end and str(r.decision or "").lower() in ("undecided", "", "pending"):
                d = (target - today).days
                items.append({
                    "contract_id": r.contract_id, "title": _title(r.contract_id),
                    "reason": f"Renewal {'notice closes' if r.notice_date else 'expires'} in {d} day(s)",
                    "due_date": target.isoformat(), "urgency": _urgency(d),
                })
        # Approvals pending and assigned to me (or unassigned)
        for a in db.scalars(
            select(ApprovalRequest).where(
                ApprovalRequest.org_id == org,
                ApprovalRequest.contract_id.in_(accessible_ids),
                ApprovalRequest.status == "pending",
            )
        ).all():
            if a.approver_user_id in (None, user.id):
                d = (a.due_at.date() - today).days if a.due_at else None
                items.append({
                    "contract_id": a.contract_id, "title": _title(a.contract_id),
                    "reason": "Your approval is pending",
                    "due_date": a.due_at.date().isoformat() if a.due_at else None, "urgency": _urgency(d),
                })
        # Obligations due within the window or already overdue, and not closed. The daily sweep moves a
        # row open -> due_soon -> overdue, so an "open only" list dropped each one the day it turned urgent.
        # Not those of a closed or archived contract: it is no longer tracked, and the sweep froze them.
        from app.obligations.service import live_contract_ids

        for o in db.scalars(
            select(Obligation).where(
                Obligation.org_id == org,
                Obligation.contract_id.in_(accessible_ids),
                Obligation.contract_id.in_(live_contract_ids()),
                Obligation.deleted_at.is_(None),
                Obligation.due_date <= window_end,
                Obligation.status.not_in((ObligationStatus.COMPLETED, ObligationStatus.CANCELLED)),
            )
        ).all():
            d = (o.due_date - today).days
            items.append({
                "contract_id": o.contract_id, "title": _title(o.contract_id),
                "reason": f"Obligation {'overdue' if d < 0 else 'due'}: {(o.description or '')[:80]}",
                "due_date": o.due_date.isoformat(), "urgency": _urgency(d),
            })
        # Signatures still in flight (defensive — skip silently if the model shape differs)
        try:
            for s in db.scalars(
                select(SignatureRequest).where(
                    SignatureRequest.org_id == org,
                    SignatureRequest.contract_id.in_(accessible_ids),
                )
            ).all():
                if str(getattr(s, "status", "") or "").lower() not in ("completed", "voided", "declined", "cancelled"):
                    items.append({
                        "contract_id": getattr(s, "contract_id", None), "title": _title(getattr(s, "contract_id", "")),
                        "reason": "Awaiting signature", "due_date": None, "urgency": "medium",
                    })
        except Exception:  # pragma: no cover - never let one source break the worklist
            logging.getLogger(__name__).debug("worklist source failed; skipping", exc_info=True)
        # Obligations nobody has a date for, and Active contracts whose obligations were never read or failed to read:
        # silence on these read as "nothing needs me", which is exactly what the page's red row and tile say is not so.
        # Last, because they are one per contract and tie with signatures on urgency and date: the sort is stable and
        # the cut at 40 keeps insertion order, so earlier they would push every "Awaiting signature" off the list.
        from app.obligations.assistant import date_gap_items, unread_items

        items.extend(date_gap_items(db, user))
        items.extend(unread_items(db, user))
        rank = {"overdue": 0, "high": 1, "medium": 2}
        items.sort(key=lambda x: (rank.get(x["urgency"], 3), x["due_date"] or "9999-12-31"))
        return {"window_days": payload.window_days, "count": len(items), "total": len(items), "items": items[:40]}

    def _contract_handles(
        self, db: Session, *, user: User, session_id: str, contract_ids: list[str]
    ) -> dict[str, str]:
        """Handles for these contracts in this chat, minted in one pass: the chat's handles
        are read once, so a long list does not cost two queries per contract."""
        handles = {
            h.contract_id: h.handle
            for h in db.scalars(
                select(AssistantContractHandle).where(
                    AssistantContractHandle.org_id == user.org_id,
                    AssistantContractHandle.session_id == session_id,
                )
            ).all()
        }
        for contract_id in contract_ids:
            if contract_id not in handles:
                handles[contract_id] = f"contract-{len(handles)}"
                db.add(AssistantContractHandle(
                    org_id=user.org_id, session_id=session_id, contract_id=contract_id,
                    handle=handles[contract_id], created_by_user_id=user.id, updated_by_user_id=user.id,
                ))
        db.flush()
        return handles

    def _find_contracts(self, db: Session, *, payload: FindContractsInput, user: User, session_id: str) -> dict[str, Any]:
        like = _like_contains(payload.query.strip())
        found = select(Contract).where(
            Contract.org_id == user.org_id,
            Contract.deleted_at.is_(None),
            accessible_contract_filter(user),
            or_(
                Contract.title.ilike(like, escape="\\"),
                Contract.counterparty_name.ilike(like, escape="\\"),
            ),
        )
        rows = db.scalars(found.limit(8)).all()
        total = db.scalar(select(func.count()).select_from(found.subquery())) or 0
        handles = self._contract_handles(db, user=user, session_id=session_id, contract_ids=[c.id for c in rows])
        matches = [{
            "contract_id": c.id, "title": c.title, "counterparty_name": c.counterparty_name,
            "lifecycle_stage": c.lifecycle_stage, "handle": handles[c.id],
        } for c in rows]
        return {"query": payload.query, "found": len(matches), "total": total, "matches": matches}

    async def _query_contracts(
        self, db: Session, *, payload: QueryContractsInput, user: User, session_id: str
    ) -> dict[str, Any]:
        """Every "which / how many contracts" question: the typed filter runs over EVERY contract
        the user can open (code decides), and the AI reads wording no field answers. The model
        gets counts, reasons and lists, never ids it could mistake for the whole book."""
        flt = PortfolioFilter.model_validate(payload.model_dump(exclude={"question"}))
        # Off the event loop: it reads every accessible contract and dispatches the reading.
        result = await run_in_threadpool(
            run_portfolio_filter, db, user=user, flt=flt, question=payload.question
        )
        deadline = time.monotonic() + QUERY_WAIT_SECONDS
        while not reading_finished(result) and time.monotonic() < deadline:
            db.commit()  # nothing is held open while the worker reads
            await asyncio.sleep(QUERY_POLL_SECONDS)
            db.expire_all()
            result = await run_in_threadpool(portfolio_result, db, user=user, meta=result)

        # The model gets the counts and at most QUERY_LIST_LIMIT of each list (none for "how
        # many"): a full list on a big book would fill its context and be re-paid every turn.
        # The complete lists are on the Brain page for the same question.
        shown = 0 if result["count_only"] else QUERY_LIST_LIMIT
        matches, unknown = result["matches"][:shown], result["unknown"][:shown]
        handles = self._contract_handles(
            db, user=user, session_id=session_id,
            contract_ids=[m["contract_id"] for m in matches] + [u["contract_id"] for u in unknown],
        )
        summary = f"Checked {result['checked']} of {result['total']} contracts · {result['matched']} match"
        out: dict[str, Any] = {
            "question": result["question"],
            "conditions": result["conditions"],
            "total": result["total"],
            "checked": result["checked"],
            "matched": result["matched"],
            "unknown_count": len(result["unknown"]),
            "unknown_reasons": result["unknown_reasons"],
            "not_checked": result["not_checked"],
            "complete": result["complete"],
            "count_only": result["count_only"],
            "confidence": result["confidence"],
            # No contract_id in the items: _model_safe_result would turn each into a handle with
            # two queries apiece. The handles are minted above in one pass.
            "matches": [
                {"contract_handle": handles[m["contract_id"]], "title": m["title"],
                 "counterparty_name": m["counterparty_name"], "why": m["why"]}
                for m in matches
            ],
            "unknown": [
                {"contract_handle": handles[u["contract_id"]], "title": u["title"], "reason": u["reason"]}
                for u in unknown
            ],
        }
        omitted = {"matches_omitted": result["matched"] - len(matches),
                   "unknown_omitted": len(result["unknown"]) - len(unknown)}
        out.update({k: n for k, n in omitted.items() if n})
        if any(omitted.values()):
            out["list_note"] = ("Lists shortened for you; the counts are complete. The full lists are on the "
                                "Contract Brain page for the same question.")
        reading = result["reading"]
        if reading:
            out["reading"] = {k: reading[k] for k in ("contracts", "done", "failed", "estimate_usd", "started")}
            if reading["tabular_review_id"]:
                out["review_url"] = f"/tabular-reviews/{reading['tabular_review_id']}"
            if not reading_finished(result):
                progress = f"the AI is still reading {reading['done']} of {reading['contracts']} contracts"
                summary += f" · {progress}"
                out["reading_note"] = (
                    f"Not final: {progress} after {QUERY_WAIT_SECONDS} seconds. The matches are only what is "
                    "decided so far. The table at review_url keeps filling: say so, with the progress, and "
                    "point the user to it for the final answers."
                )
        out["summary"] = summary
        return out

    def _list_obligations(self, db: Session, *, payload: ListObligationsInput, user: User) -> dict[str, Any]:
        from app.obligations.assistant import (
            UNREAD_LISTED,
            date_note,
            obligations_note,
            unread_contracts,
        )
        from app.obligations.dates import date_state
        from app.obligations.service import ObligationsService, visible_obligations

        # The same obligations the Obligations page lists (a closed or archived contract is no longer tracked), so the
        # chat and the page cannot give two answers.
        query = visible_obligations(user)
        if payload.due_within_days is not None:
            today = utcnow().date()
            query = query.where(
                Obligation.due_date.isnot(None),
                Obligation.due_date >= today,
                Obligation.due_date <= today + timedelta(days=payload.due_within_days),
            )
        rows = db.execute(
            query.order_by(Obligation.due_date.asc().nulls_last(), Obligation.contract_id, Obligation.created_at, Obligation.id)
        ).all()

        def _row(o: Obligation, title: str | None, counterparty: str | None) -> dict[str, Any]:
            return {
                "obligation_id": o.id, "description": (o.description or "")[:160],
                "contract_id": o.contract_id, "contract_title": title, "counterparty": counterparty,
                "due_date": o.due_date.isoformat() if o.due_date else None,
                "status": o.status, "type": o.obligation_type,
                # No date is not "not due": each row says which kind of no-date it is, and why.
                "date_state": date_state(o), "date_note": date_note(o),
            }

        items = [_row(o, title, counterparty) for o, title, counterparty in rows]
        # Over the whole portfolio, not just the rows above (a "due in 30 days" list leaves out every undated one), and
        # the Active contracts whose obligations are not read: an empty list for those is "unknown", not "none".
        portfolio = ObligationsService(db).summary(user=user)
        unread = unread_contracts(db, user)
        extra = {
            "dates": portfolio["dates"], "needs_date": portfolio["needs_date"],
            "unread_contracts": unread[:UNREAD_LISTED], "unread_total": len(unread),
            "summary": obligations_note(summary=portfolio, windowed=payload.due_within_days is not None, unread=unread),
        }
        if payload.group_by == "counterparty":
            groups: dict[str, list] = {}
            for it in items:
                groups.setdefault(it["counterparty"] or "Unspecified", []).append(it)
            return {"due_within_days": payload.due_within_days, "count": len(items), "grouped_by": "counterparty", "groups": groups, **extra}
        return {"due_within_days": payload.due_within_days, "count": len(items), "obligations": items, **extra}

    def _get_contract_status(
        self,
        db: Session,
        *,
        payload: ContractHandleInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        from app.workflows.service import WorkflowService

        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        # The same readiness the contract page shows, so what the chat says about
        # "what's left" is what the Lifecycle and Review tabs say.
        review = ContractService(db).compute_review_status(contract=contract)
        workflows = WorkflowService(db)
        run = workflows.get_run_for_contract(contract_id=contract.id, org_id=contract.org_id)
        workflow = None
        if run is not None:
            view = workflows.serialize_run(run)
            steps = view["steps"]
            cur = next((x for x in steps if x["idx"] == view["current_index"]), None)
            nxt = next((x for x in steps if cur is not None and x["idx"] == cur["idx"] + 1), None)

            def _brief(step: dict[str, Any] | None) -> dict[str, Any] | None:
                if step is None:
                    return None
                return {
                    "name": step["name"],
                    "type": step["type"],
                    "status": step["status"],
                    "assigned_to": step.get("assignee_label") or step.get("team_label"),
                }

            workflow = {
                "name": view["flow_name"],
                "status": view["status"],
                "current_step": _brief(cur),
                "next_step": _brief(nxt),
            }
        # The band computed now from the playbook review of this text; 'unknown' (with
        # why) rather than the hand-settable legacy risk_level.
        risk = contract_risk(db, contract)
        return {
            "contract_id": contract.id,
            "title": contract.title,
            "lifecycle_stage": contract.lifecycle_stage,
            "risk_band": risk["band"],
            "risk_note": risk["note"],
            "counterparty_name": contract.counterparty_name,
            "current_authoritative_version_id": contract.current_authoritative_version_id,
            "open_suggestions": review["pending_redlines"],
            "open_issues": review["open_issues"],
            "open_comments": review["open_comments"],
            "ready_for_approval": review["ready_for_approval"],
            "next_step": review["next_step"],
            "workflow": workflow,
        }

    def _list_playbooks(self, db: Session, *, payload: ContractHandleInput | None = None, user: User,
                        session_id: str = "") -> dict[str, Any]:
        playbooks = db.scalars(
            select(Playbook)
            .where(Playbook.org_id == user.org_id, Playbook.deleted_at.is_(None))
            .order_by(Playbook.updated_at.desc())
        ).all()
        recommended = None
        if payload is not None and (payload.contract_handle or payload.contract_id):
            # The picker used to preselect whatever came first (Consultancy, for an NDA).
            contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
            recommended = PlaybooksService(db).playbook_for_contract(contract)
        if recommended is not None:
            playbooks = sorted(playbooks, key=lambda pb: pb.id != recommended.id)
        out: list[dict[str, Any]] = []
        for pb in playbooks:
            versions = db.scalars(
                select(PlaybookVersion)
                .where(
                    PlaybookVersion.org_id == user.org_id,
                    PlaybookVersion.playbook_id == pb.id,
                )
                .order_by(PlaybookVersion.version_number.desc())
            ).all()
            out.append(
                {
                    "playbook_id": pb.id,
                    "name": pb.name,
                    "status": pb.status,
                    "recommended": recommended is not None and pb.id == recommended.id,
                    "description": pb.description,
                    "versions": [
                        {
                            "playbook_version_id": v.id,
                            "version_number": v.version_number,
                            "status": v.status,
                            "summary": v.summary,
                            "is_current": v.id == pb.current_version_id,
                        }
                        for v in versions
                    ],
                }
            )
        return {"playbooks": out}

    async def _draft_from_template(self, db: Session, *, payload: DraftFromTemplateInput, user: User) -> dict[str, Any]:
        """Our own paper: the org's saved template wording (else the shipped default), filled and saved
        as a new contract with no request. Anything the user did not give falls back to the template's
        playbook position, so the drafter lists what was assumed."""
        from app.drafting_templates.service import TEMPLATES, current_wording, get_type
        from app.intake.drafting import render_document
        from app.organizations.models import Organization

        org = db.get(Organization, user.org_id)
        body = current_wording(db, user.org_id, get_type(db, user.org_id, payload.doc_type)).body
        text = render_document(payload.doc_type, company=(org.name if org else "") or "Our Company",
                               counterparty=payload.counterparty,
                               effective=payload.effective_date or datetime.now(UTC).date().isoformat(),
                               fields=payload.fields, body=body)
        title = f"{TEMPLATES[payload.doc_type]['name']} — {payload.counterparty}"
        body_text, content = _render_structured_contract_docx(title=title, sections=[("", text)])
        assumptions = [(f"Drafted from the organization's {payload.doc_type} template; anything not given above "
                        "uses the template's default position.")]
        return await self._generate_contract_docx(
            db, payload=GenerateContractInput(title=title, instructions="", user_chose_free_drafting=True),
            user=user, prebuilt=(body_text, content, assumptions))

    async def _generate_contract_docx(
        self,
        db: Session,
        *,
        payload: GenerateContractInput,
        user: User,
        prebuilt: tuple[str, bytes, list] | None = None,
    ) -> dict[str, Any]:
        # Draft the real contract with the AI skill. Fall back to a structured
        # skeleton only if the skill is unavailable or returns nothing usable,
        # so the tool never hard-fails mid-conversation.
        if prebuilt is not None:
            body_text, content, assumptions = prebuilt
        else:
            drafted = None
            try:
                from app.ai.controller import ai_controller

                drafted = await ai_controller.run_structured_skill(
                    db,
                    skill_name="contract_docx_generation",
                    org_id=user.org_id,
                    created_by_user_id=user.id,
                    input_payload={
                        "title": payload.title,
                        "instructions": payload.instructions,
                    },
                    commit=False,
                )
            except Exception:
                logging.getLogger(__name__).warning(
                    "contract_docx_generation skill failed; using skeleton", exc_info=True
                )
            if drafted is None or not getattr(drafted, "sections", None):
                # The model returned no sections (commonly: the request is too
                # large for one pass). Fail loudly instead of silently emitting a
                # placeholder skeleton that looks like a real contract and then
                # gets redlined/accepted.
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "The drafting model returned no contract sections. This usually "
                    "means the request was too broad for a single pass — try again "
                    "or split it into a tighter scope (fewer/known sections).",
                )
            body_text, content = _render_structured_contract_docx(
                title=getattr(drafted, "title", None) or payload.title,
                sections=[(s.heading, s.body) for s in drafted.sections],
            )
            # Not in the contract text (see _render_structured_contract_docx); the
            # drafter sees them in the tool result, the timeline keeps them.
            assumptions = _drafting_assumptions(drafted)
        storage_object = _store_docx(
            db,
            org_id=user.org_id,
            user_id=user.id,
            filename=f"{_safe_filename(payload.title)}.docx",
            content=content,
            storage=self.storage,
        )
        contract = Contract(
            org_id=user.org_id,
            title=payload.title,
            lifecycle_stage=ContractLifecycleStage.DRAFTING,
            owner_user_id=user.id,
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(contract)
        db.flush()
        contract_file = ContractFile(
            org_id=user.org_id,
            contract_id=contract.id,
            file_label=storage_object.filename,
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(contract_file)
        db.flush()
        version = ContractVersion(
            org_id=user.org_id,
            contract_id=contract.id,
            contract_file_id=contract_file.id,
            version_number=1,
            storage_object_id=storage_object.id,
            source=ContractVersionSource.ASSISTANT_GENERATED,
            change_summary="Assistant-generated DOCX",
            is_authoritative=True,
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(version)
        db.flush()
        snapshot = ContractTextSnapshot(
            org_id=user.org_id,
            contract_id=contract.id,
            contract_version_id=version.id,
            extraction_method="assistant_generated_text",
            extraction_quality_score=1.0,
            text=body_text,
            page_map=None,
            validation_status="complete",
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(snapshot)
        db.flush()
        version.text_snapshot_id = snapshot.id
        # Clause structure like every other new version, or clause extraction falls back to
        # the old full-text skill that cuts off on long contracts.
        ContractFilesService(db)._persist_document_elements(snapshot, elements=[])
        contract_file.current_version_id = version.id
        contract.current_contract_file_id = contract_file.id
        contract.current_authoritative_version_id = version.id
        write_audit_log(
            db,
            action="assistant.contract_generated",
            resource_type="contract",
            resource_id=contract.id,
            org_id=user.org_id,
            actor_user_id=user.id,
            after={
                "contract_file_id": contract_file.id,
                "contract_version_id": version.id,
                "storage_object_id": storage_object.id,
            },
        )
        write_timeline_event(
            db,
            org_id=user.org_id,
            resource_type="contract",
            resource_id=contract.id,
            event_type="assistant.contract_generated",
            title="Assistant generated contract",
            actor_user_id=user.id,
            details={"contract_version_id": version.id, "assumptions": assumptions},
        )
        # Kept as the module-level wrapper (not ContractFilesService directly) —
        # tests/test_ai_architecture_wiring.py pins this literal assignment via
        # inspect.getsource(_generate_contract_docx).
        from app.contract_files.service import _queue_initial_contract_jobs

        queued_jobs = _queue_initial_contract_jobs(
            db, user=user, contract=contract, version=version, snapshot=snapshot
        )
        db.flush()
        queued_job_ids = [job.id for job in queued_jobs]
        # Commit so the JobRun rows are visible before the Celery worker
        # picks them up (same ordering guarantee as the upload pipeline).
        db.commit()
        jobs_service = JobsService(db)
        dispatched_job_types = []
        dispatch_errors = []
        for job_id in queued_job_ids:
            job = db.get(JobRun, job_id)
            if job is not None:
                try:
                    jobs_service.dispatch_job(job=job)
                    dispatched_job_types.append(job.job_type)
                except Exception as exc:
                    dispatch_errors.append(
                        {"job_id": job.id, "job_type": job.job_type, "error": str(exc)}
                    )
        if dispatched_job_types or dispatch_errors:
            write_timeline_event(
                db,
                org_id=user.org_id,
                resource_type="contract",
                resource_id=contract.id,
                event_type="contract.ai_jobs_dispatched",
                title="Contract AI jobs dispatched",
                actor_user_id=user.id,
                details={
                    "dispatched_job_types": dispatched_job_types,
                    "dispatch_errors": dispatch_errors,
                },
            )
        db.commit()
        return {
            "status": "created",
            "artifact_type": "generated_contract",
            "contract_id": contract.id,
            "contract_file_id": contract_file.id,
            "contract_version_id": version.id,
            "storage_object_id": storage_object.id,
            "assumptions": assumptions,
        }

    async def _edit_contract(
        self,
        db: Session,
        *,
        payload: EditContractInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        version = db.get(ContractVersion, contract.current_authoritative_version_id) if contract.current_authoritative_version_id else None
        if version is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Current contract version not found")
        contract_file = db.get(ContractFile, version.contract_file_id)
        if contract_file is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Contract file not found")
        source_snapshot = db.get(ContractTextSnapshot, version.text_snapshot_id) if version.text_snapshot_id else None
        source_text = source_snapshot.text if source_snapshot else ""

        # Ask the AI for targeted, exactly-quoted edits and anchor each one to
        # its real position in the source so the redline lands in the right
        # place. Fall back to a single whole-document proposal if the skill is
        # unavailable, so the tool never hard-fails mid-conversation.
        anchored: list[dict[str, Any]] = []
        left_blank: list[str] = []
        summary: str | None = None
        if source_text.strip():
            try:
                from app.ai.controller import ai_controller

                suggestion_out = await ai_controller.run_structured_skill(
                    db,
                    skill_name="contract_edit_suggestions",
                    org_id=user.org_id,
                    created_by_user_id=user.id,
                    input_payload={
                        "contract_id": contract.id,
                        "instructions": payload.instructions,
                        # Clause-scoped retrieval: send the model only the clauses
                        # the instruction is about, not the whole truncated doc.
                        "focus_query": payload.instructions,
                    },
                    resource_type="contract",
                    resource_id=contract.id,
                    commit=False,
                )
                summary = getattr(suggestion_out, "summary", None)
                # A fix with a fill-in blank in it ("[INSERT CORRECT EXPIRY DATE]") isn't a fix: accepted,
                # it puts the blank in the contract, and the automatic re-review then flags it and asks
                # for another. Leave such an edit out; a person has to supply the fact.
                suggested, left_blank = _without_blanks(list(getattr(suggestion_out, "edits", []) or []))
                anchored = _anchor_suggestions(source_text, suggested)
            except Exception:
                logging.getLogger(__name__).warning(
                    "contract_edit_suggestions skill failed; using fallback",
                    exc_info=True,
                )

        applied = [a for a in anchored if a.get("applied")]
        if not applied and left_blank:
            raise _blank_refusal(left_blank)
        if not applied:
            # No anchored edits the model could quote exactly (commonly: the
            # source is a placeholder/skeleton, or the request was too broad).
            # Fail loudly instead of echoing the whole document back as a fake
            # single "tracked change" that can be accepted.
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Couldn't produce tracked changes — the model could not locate "
                "specific language to revise. The document may be a placeholder "
                "draft, or the instruction may be too broad. Re-draft the "
                "contract properly first, or give a more targeted change.",
            )
        proposed_text = _apply_anchored(source_text, anchored)
        edit_docx = _build_redline_docx(
            title=contract.title,
            base_version_number=version.version_number,
            source_text=source_text,
            anchored=anchored,
        )

        storage_object = _store_docx(
            db,
            org_id=user.org_id,
            user_id=user.id,
            filename=f"{_safe_filename(contract.title)}-assistant-edit-v{version.version_number}.docx",
            content=edit_docx,
            storage=self.storage,
        )
        edit_version = ContractVersion(
            org_id=user.org_id,
            contract_id=contract.id,
            contract_file_id=contract_file.id,
            version_number=ContractFilesService(db).next_version_number(contract_file.id),
            storage_object_id=storage_object.id,
            source=ContractVersionSource.ASSISTANT_EDIT,
            change_summary=(
                summary
                or f"Assistant edit proposal: {payload.instructions[:240]}"
            )[:240],
            is_authoritative=False,
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(edit_version)
        db.flush()
        snapshot = ContractTextSnapshot(
            org_id=user.org_id,
            contract_id=contract.id,
            contract_version_id=edit_version.id,
            extraction_method="assistant_edit_text",
            extraction_quality_score=1.0,
            text=proposed_text,
            page_map=source_snapshot.page_map if source_snapshot else None,
            ocr_provider=source_snapshot.ocr_provider if source_snapshot else None,
            validation_status="complete",
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(snapshot)
        db.flush()
        edit_version.text_snapshot_id = snapshot.id

        # One ContractEdit per suggestion, carrying its anchor so the document
        # view can highlight exactly where the change applies. Every row links
        # back to the single proposal version (accept adopts the redline).
        edit_rows: list[ContractEdit] = []
        for a in anchored:
            row = ContractEdit(
                org_id=user.org_id,
                contract_id=contract.id,
                contract_version_id=version.id,
                edit_type=a.get("edit_type") or "replace",
                status="proposed",
                original_text=a.get("original_text"),
                replacement_text=a.get("replacement_text"),
                rationale=a.get("rationale"),
                citation=[
                    {
                        "type": "assistant_edit_version",
                        "contract_version_id": edit_version.id,
                    },
                    {
                        "type": "anchor",
                        "start": a.get("start", -1),
                        "end": a.get("end", -1),
                        "matched": bool(a.get("matched")),
                        "applied": bool(a.get("applied")),
                        "block_id": a.get("block_id"),
                        "risk_level": a.get("risk_level", "medium"),
                    },
                    *[
                        {"type": "source_quote", "quote": q}
                        for q in (a.get("citations") or [])
                    ],
                ],
                created_by_user_id=user.id,
                updated_by_user_id=user.id,
            )
            db.add(row)
            edit_rows.append(row)
        db.flush()

        # The proposed edit is NOT authoritative and must not become the file's
        # current version until it is explicitly accepted via accept_contract_edit.
        primary_edit = edit_rows[0]
        write_audit_log(
            db,
            action="assistant.contract_edit_created",
            resource_type="contract_edit",
            resource_id=primary_edit.id,
            org_id=user.org_id,
            actor_user_id=user.id,
            after={
                "contract_id": contract.id,
                "base_version_id": version.id,
                "contract_version_id": edit_version.id,
                "edits": len(edit_rows),
            },
        )
        write_timeline_event(
            db,
            org_id=user.org_id,
            resource_type="contract",
            resource_id=contract.id,
            event_type="assistant.tracked_change_created",
            title="Assistant tracked-change version created",
            actor_user_id=user.id,
            details={
                "contract_edit_id": primary_edit.id,
                "contract_version_id": edit_version.id,
                "edits": len(edit_rows),
            },
        )
        db.flush()
        result_citations = [
            {"type": "edit", "excerpt": q}
            for a in anchored
            for q in (a.get("citations") or [])
            if q
        ]
        return {
            "status": "created",
            "artifact_type": "assistant_edit",
            "contract_id": contract.id,
            "base_version_id": version.id,
            "contract_version_id": edit_version.id,
            "contract_edit_id": primary_edit.id,
            "edits": len(edit_rows),
            "summary": summary,
            "citations": result_citations,
        }

    async def _redraft_contract(
        self,
        db: Session,
        *,
        payload: RedraftContractInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        """Rewrite the WHOLE contract into a complete new version.

        Unlike edit_contract (which anchors quoted tracked changes and fails
        when there is little existing language to quote), this generates a full,
        properly-structured document from the current text + metadata and saves
        it as a new version that becomes the current/authoritative document. The
        prior version stays in history for rollback.
        """
        contract = self._resolve_contract(
            db, payload=payload, user=user, session_id=session_id
        )
        version = (
            db.get(ContractVersion, contract.current_authoritative_version_id)
            if contract.current_authoritative_version_id
            else None
        )
        contract_file = db.get(ContractFile, version.contract_file_id) if version else None
        source_snapshot = (
            db.get(ContractTextSnapshot, version.text_snapshot_id)
            if version and version.text_snapshot_id
            else None
        )
        source_text = source_snapshot.text if source_snapshot else ""

        # Compose a rich redraft brief from the contract's known metadata + the
        # current (possibly stub) text + the user's instructions.
        meta: list[str] = [f"Title: {contract.title}"]
        if contract.counterparty_name:
            meta.append(f"Counterparty: {contract.counterparty_name}")
        if contract.contract_type:
            meta.append(f"Contract type: {contract.contract_type}")
        if contract.value_amount is not None:
            meta.append(
                f"Contract value: {contract.value_amount} {contract.currency or ''}".strip()
            )
        if contract.jurisdiction:
            meta.append(f"Governing law / jurisdiction: {contract.jurisdiction}")
        if contract.effective_date:
            meta.append(f"Effective date: {contract.effective_date}")
        if contract.expiration_date:
            meta.append(f"Expiration date: {contract.expiration_date}")
        brief = (
            "Redraft this into a COMPLETE, professional, properly-structured "
            "agreement with all standard sections (parties & recitals, "
            "definitions, scope of services, fees & payment, term & termination, "
            "confidentiality, intellectual property, warranties, indemnification, "
            "limitation of liability, governing law, dispute resolution, notices, "
            "miscellaneous, and a signature block). Preserve the parties, "
            "commercial terms, and intent below; expand thin language into full "
            "clauses; keep every [TO BE CONFIRMED: ...] placeholder unless the "
            "metadata or additional instructions below supply that term.\n\n"
            "CONTRACT METADATA:\n" + "\n".join(meta) + "\n\n"
            "CURRENT DRAFT (may be a stub — expand it):\n"
            + (source_text.strip() or "(empty — draft from the metadata above)")
            + "\n\nADDITIONAL INSTRUCTIONS: "
            + (
                payload.instructions.strip()
                or "Produce a complete contract."
            )
        )

        from app.ai.controller import ai_controller

        drafted = await ai_controller.run_structured_skill(
            db,
            skill_name="contract_docx_generation",
            org_id=user.org_id,
            created_by_user_id=user.id,
            input_payload={"title": contract.title, "instructions": brief},
            resource_type="contract",
            resource_id=contract.id,
            commit=False,
        )
        if drafted is None or not getattr(drafted, "sections", None):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "The drafting model returned no contract sections. Try again, or "
                "give a tighter scope (e.g. name the sections you need).",
            )

        body_text, content = _render_structured_contract_docx(
            title=getattr(drafted, "title", None) or contract.title,
            sections=[(s.heading, s.body) for s in drafted.sections],
        )
        assumptions = _drafting_assumptions(drafted)
        storage_object = _store_docx(
            db,
            org_id=user.org_id,
            user_id=user.id,
            filename=f"{_safe_filename(contract.title)}-redraft.docx",
            content=content,
            storage=self.storage,
        )

        # Attach the redraft as a new version of the contract's file (create a
        # file if the contract somehow has none yet).
        if contract_file is None:
            contract_file = ContractFile(
                org_id=user.org_id,
                contract_id=contract.id,
                file_label=storage_object.filename,
                created_by_user_id=user.id,
                updated_by_user_id=user.id,
            )
            db.add(contract_file)
            db.flush()

        new_version = ContractVersion(
            org_id=user.org_id,
            contract_id=contract.id,
            contract_file_id=contract_file.id,
            version_number=ContractFilesService(db).next_version_number(contract_file.id),
            storage_object_id=storage_object.id,
            source=ContractVersionSource.ASSISTANT_GENERATED,
            change_summary=(
                f"AI full redraft: {payload.instructions[:200]}"
                if payload.instructions.strip()
                else "AI full redraft"
            )[:240],
            is_authoritative=False,  # promoted below, once the current one is demoted
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(new_version)
        db.flush()
        snapshot = ContractTextSnapshot(
            org_id=user.org_id,
            contract_id=contract.id,
            contract_version_id=new_version.id,
            extraction_method="assistant_generated_text",
            extraction_quality_score=1.0,
            text=body_text,
            page_map=None,
            validation_status="complete",
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(snapshot)
        db.flush()
        new_version.text_snapshot_id = snapshot.id
        # New text: split into clauses like any other version.
        ContractFilesService(db)._persist_document_elements(snapshot, elements=[])

        # The redraft becomes the current/authoritative document; the prior
        # version stays in history for rollback. promote_version demotes first:
        # inserting a second authoritative version broke uq_contract_version_authoritative.
        ContractFilesService(db).promote_version(
            contract=contract, version=new_version, actor_user_id=user.id
        )
        contract.current_contract_file_id = contract_file.id
        contract_file.current_version_id = new_version.id

        write_audit_log(
            db,
            action="assistant.contract_redrafted",
            resource_type="contract",
            resource_id=contract.id,
            org_id=user.org_id,
            actor_user_id=user.id,
            after={
                "contract_id": contract.id,
                "new_version_id": new_version.id,
                "sections": len(drafted.sections),
            },
        )
        write_timeline_event(
            db,
            org_id=user.org_id,
            resource_type="contract",
            resource_id=contract.id,
            event_type="assistant.contract_redrafted",
            title="Assistant redrafted the contract into a new version",
            actor_user_id=user.id,
            details={
                "new_version_id": new_version.id,
                "sections": len(drafted.sections),
                "assumptions": assumptions,
            },
        )
        # The redraft is the current version: analyse it like any other (commits, then
        # dispatches metadata/clause/embeddings, as generate_contract does).
        ContractFilesService(db).requeue_contract_ai_jobs(
            user=user, contract=contract, version=new_version
        )
        return {
            "status": "created",
            "artifact_type": "generated_contract",
            "contract_id": contract.id,
            "contract_version_id": new_version.id,
            "version_number": new_version.version_number,
            "sections": len(drafted.sections),
            "assumptions": assumptions,
        }

    async def _run_playbook_review(
        self,
        db: Session,
        *,
        payload: PlaybookToolInput,
        user: User,
        session_id: str,
        create_redline: bool,
    ) -> dict[str, Any]:
        if not has_permission(user.permission_values, "contract:read"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: contract:read")
        if not has_permission(user.permission_values, "playbook:run"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: playbook:run")
        if create_redline and not has_permission(user.permission_values, "contract:redline"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: contract:redline")
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        playbooks_service = PlaybooksService(db)
        playbook = _playbook_by_ref(db, playbooks_service, ref=payload.playbook_id, contract=contract, user=user)
        version = playbooks_service.select_run_version(
            playbook=playbook,
            org_id=user.org_id,
            version_id=payload.playbook_version_id,
            test_mode=payload.test_mode,
        )
        # This tool previously never attempted a real review at all — it always
        # fell straight to execute_playbook_run's deterministic engine. Match the
        # real skill call already used by the /run route and auto_review_contract.
        from app.ai.controller import ai_controller
        from app.ai.schemas import PlaybookReviewOutput

        rules = playbooks_service._auto_rule_payloads(org_id=user.org_id, playbook_version_id=version.id)
        ai_output = None
        ai_error = None
        try:
            raw = await ai_controller.run_structured_skill(
                db, skill_name="playbook_review", org_id=user.org_id, created_by_user_id=user.id,
                input_payload={
                    "contract_id": contract.id,
                    "contract_version_id": contract.current_authoritative_version_id,
                    "playbook_id": playbook.id, "playbook_version_id": version.id, "rules": rules,
                },
                resource_type="contract", resource_id=contract.id,
            )
            ai_output = PlaybookReviewOutput.model_validate(raw)
        except Exception as exc:
            ai_error = f"{exc.__class__.__name__}: {exc}"
        artifacts = execute_playbook_run(
            db,
            user=user,
            playbook=playbook,
            version=version,
            contract=contract,
            create_redline=create_redline,
            ai_output=ai_output,
            ai_error=ai_error,
        )
        db.flush()
        result = {
            "status": artifacts.run.status,
            "artifact_type": "playbook_redline" if artifacts.redline_version else "playbook_review",
            "model_name": artifacts.run.model_name,
            "ai_error": ai_error,
            # False for a keyword-only fallback: the model must not report an AI
            # review that never ran.
            "ai_review_ran": artifacts.run.status == "succeeded",
            "contract_id": contract.id,
            "playbook_id": playbook.id,
            "playbook_version_id": version.id,
            "playbook_name": playbook.name,
            "playbook_run_id": artifacts.run.id,
            "deviation_count": len(artifacts.deviations),
            "deviations": [
                {
                    "playbook_deviation_id": row.id,
                    "clause_type": row.clause_type,
                    "severity": row.severity,
                    "issue": row.issue,
                    "suggested_fix": row.suggested_fix,
                }
                for row in artifacts.deviations
            ],
        }
        if artifacts.redline_version is not None:
            result.update(
                {
                    "base_version_id": artifacts.contract_edit.contract_version_id if artifacts.contract_edit else None,
                    "contract_version_id": artifacts.redline_version.id,
                    "contract_edit_id": artifacts.contract_edit.id if artifacts.contract_edit else None,
                }
            )
        if create_redline and not payload.test_mode:
            # Same follow-up as the Playbooks page's run: queue the job that drafts a change for
            # each issue the review found no wording for. It needs the review saved first (the
            # job runs in a worker) so commit; best-effort, the review has succeeded either way.
            from app.contract_files import issue_fixes

            db.commit()
            job = issue_fixes.start_after_review(
                db, contract=contract, actor_user_id=user.id, playbook_run_id=artifacts.run.id
            )
            if job is not None:
                result["issue_fix_job_id"] = job.id
        return result

    async def _ask_contract_brain(
        self,
        db: Session,
        *,
        payload: BrainAskInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        from app.ai.controller import ai_controller
        from app.ai.schemas import BrainAnswerOutput
        from app.contract_brain.grounding import ground_answer

        contract_id = payload.contract_id
        if payload.contract_handle or (payload.query_scope == "contract" and contract_id):
            contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
            contract_id = contract.id
        if payload.query_scope == "contract" and not contract_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "contract handle or contract_id is required")
        # The Brain page's retrieval, off the event loop (DB queries plus an embedding call).
        context = await run_in_threadpool(
            assemble_context,
            db,
            user=user,
            question=payload.question,
            scope=payload.query_scope,
            contract_id=contract_id,
        )
        source_text = context["context_text"]
        # Grounded answer — the SAME engine the Brain page uses. Retrieve (incl.
        # knowledge-graph facts), have the model answer over ONLY that context,
        # then verify every citation and cap confidence. Previously this tool
        # dumped raw context back and let the assistant assert anything.
        raw = await ai_controller.run_structured_skill(
            db,
            skill_name="contract_brain_answer",
            org_id=user.org_id,
            created_by_user_id=user.id,
            input_payload={
                "question": payload.question,
                "retrieved_context": source_text,
                "scope": payload.query_scope,
            },
            resource_type="contract" if payload.query_scope == "contract" else None,
            resource_id=contract_id if payload.query_scope == "contract" else None,
            session_id=session_id,
            commit=False,
            guardrails_handled=True,  # the assistant checked this chat turn's question and answer
        )
        answer = raw if isinstance(raw, BrainAnswerOutput) else BrainAnswerOutput.model_validate(raw)
        grounded = ground_answer(answer, source_text)
        if payload.query_scope == "portfolio":
            # Search read the best-matching passages, not every contract: say so, cap confidence.
            grounded = mark_search_partial(grounded, contract_count=len(context["contract_ids"]))
        return {
            "status": "answered",
            "scope": payload.query_scope,
            "answer": grounded["display_answer"],
            "citations": grounded["citations"],
            "confidence": grounded["confidence"],
            "limitations": grounded["limitations"],
            "grounding": grounded["grounding"],
            "verified_citations": grounded["verified_citations"],
            "total_citations": grounded["total_citations"],
            "graph_fact_count": len(context["graph_facts"]),
            "source_count": context["source_count"],
        }

    async def _send_for_signature(
        self,
        db: Session,
        *,
        payload: SignatureSendInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        if payload.override_lifecycle and not has_permission(
            user.permission_values, "contract:lifecycle_override"
        ):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "You don't have override rights, so the contract has to finish approval before it can be sent for signature.",
            )
        if contract.lifecycle_stage != ContractLifecycleStage.SIGNATURE and not payload.override_lifecycle:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Contract must reach the signature stage (approval complete) before sending for signature",
            )
        version_id = contract.current_authoritative_version_id
        version = db.get(ContractVersion, version_id)
        if version is None or version.org_id != user.org_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Contract version not found")
        storage_object = db.get(StorageObject, version.storage_object_id)
        if storage_object is None or storage_object.org_id != user.org_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Stored file not found")
        signatures = SignaturesService(db)
        signatures.validate_signature_recipients(
            contract=contract, org_id=user.org_id, recipients=payload.recipients
        )
        signatures.ensure_version_is_approved(contract=contract, version=version, override=payload.override_lifecycle)
        signatures.ensure_version_is_complete(version=version, override=payload.override_lifecycle)
        content = self.storage.read_bytes(storage_object.storage_key)
        envelope = await self.docusign.create_envelope(
            filename=storage_object.filename,
            recipients=[recipient.model_dump(mode="json") for recipient in payload.recipients],
            content=content,
        )
        signature = SignatureRequest(
            org_id=user.org_id,
            contract_id=contract.id,
            contract_version_id=version.id,
            provider_envelope_id=envelope.envelope_id,
            status=SignatureStatus.SENT,
            sent_by_user_id=user.id,
            sent_at=datetime.now(UTC),
            metadata_json=envelope.metadata,
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(signature)
        db.flush()
        for index, recipient in enumerate(payload.recipients, start=1):
            db.add(
                SignatureRecipient(
                    org_id=user.org_id,
                    signature_request_id=signature.id,
                    name=recipient.name,
                    email=str(recipient.email),
                    role=recipient.role,
                    routing_order=str(index),
                    status="sent",
                    created_by_user_id=user.id,
                    updated_by_user_id=user.id,
                )
            )
            try:
                safe_title = html.escape(contract.title or "Untitled contract")
                safe_envelope = html.escape(str(envelope.envelope_id or "mock"))
                await self.resend.send_email(
                    to=str(recipient.email),
                    subject=f"Signature requested: {contract.title}",
                    html=(
                        f"<p>You have been requested to sign <b>{safe_title}</b>.</p>"
                        f"<p>Envelope: {safe_envelope}</p>"
                    ),
                )
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "assistant signature notification email failed for %s: %s",
                    recipient.email,
                    exc,
                )
        # Already in SIGNATURE after approval → no stage change; only move when an
        # override sends from another stage.
        if contract.lifecycle_stage != ContractLifecycleStage.SIGNATURE:
            ContractLifecycleService(db).transition_contract_stage(
                contract=contract,
                to_stage=ContractLifecycleStage.SIGNATURE,
                actor_user_id=user.id,
                reason="Sent for signature by assistant",
                override=payload.override_lifecycle,
                override_authorized=payload.override_lifecycle,
            )
        db.flush()
        return {
            "status": "sent",
            "contract_id": contract.id,
            "signature_request_id": signature.id,
            "recipient_count": len(payload.recipients),
            "provider_status": envelope.status,
        }

    def _extract_obligations(
        self,
        db: Session,
        *,
        payload: ExtractObligationsInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        # Starting an extraction rewrites the contract's obligations: a reader of it may not.
        ContractService(db).get_contract_for_user(contract_id=contract.id, user=user, edit=True)
        from app.obligations.service import ObligationsService

        # The same decision the Retry button makes: a contract already read answers 409 (the reply must not say
        # "queued" for nothing), a job already on its way is not stacked, and one that ended badly is restarted.
        try:
            job, _existed, in_flight = ObligationsService(db).extraction_job(contract=contract, user=user, suffix="assistant")
        except HTTPException as exc:
            if exc.status_code != status.HTTP_409_CONFLICT:
                raise
            # Raised here, the run would end FAILED with the model never hearing why (this tool always runs after the
            # user confirms): "already read", "cancelled a moment ago" and "no readable version" are answers.
            return {
                "status": "not_started", "contract_id": contract.id, "reason": exc.detail,
                "summary": f"Nothing was queued: {exc.detail} Say so; do not say an extraction was started.",
            }
        if in_flight:
            return {
                "status": "already_running", "contract_id": contract.id, "job_id": job.id, "job_type": job.job_type,
                "summary": "Nothing new was queued: the obligations are already being read. Say so, and to check again shortly.",
            }
        job_id = job.id
        # Commit first so the new row is visible when the worker picks the message up (as _generate_contract_docx and
        # the Retry button do). A worker that wins the race raises "Job not found", the row then commits QUEUED with a
        # task id, and every later request sees a job "already running" that will never start, for two hours.
        db.commit()
        JobsService(db).dispatch_job(job=job)
        db.flush()
        return {
            "status": "queued", "contract_id": contract.id, "job_id": job_id, "job_type": "obligation_extraction",
            "summary": "Obligation extraction was queued. It takes a minute or two: do not say the obligations are ready.",
        }

    def _create_tabular_review(
        self,
        db: Session,
        *,
        payload: TabularReviewInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        contract_ids = list(dict.fromkeys(payload.contract_ids))
        for handle in payload.contract_handles:
            contract = self._resolve_contract(
                db,
                payload=ContractHandleInput(contract_handle=handle),
                user=user,
                session_id=session_id,
            )
            contract_ids.append(contract.id)
        contract_ids = list(dict.fromkeys(contract_ids))
        if not contract_ids:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "No contracts selected")
        contract_service = ContractService(db)
        for contract_id in contract_ids:
            contract_service.get_contract_for_user(contract_id=contract_id, user=user)
        review = TabularReview(
            org_id=user.org_id,
            name=payload.name,
            source_contract_ids=contract_ids,
            status="running",
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(review)
        db.flush()
        columns = []
        for position, column_payload in enumerate(payload.columns):
            column = TabularReviewColumn(
                org_id=user.org_id,
                tabular_review_id=review.id,
                name=column_payload.name,
                prompt=column_payload.prompt,
                position=position,
                created_by_user_id=user.id,
                updated_by_user_id=user.id,
            )
            db.add(column)
            db.flush()
            columns.append(column)
        cells = []
        for contract_id in contract_ids:
            for column in columns:
                cell = TabularReviewCell(
                    org_id=user.org_id,
                    tabular_review_id=review.id,
                    column_id=column.id,
                    contract_id=contract_id,
                    status=TabularCellStatus.PENDING,
                    created_by_user_id=user.id,
                    updated_by_user_id=user.id,
                )
                db.add(cell)
                db.flush()
                cells.append(cell)
        dispatch_cells(db, user=user, review=review, cells=cells)
        return {
            "status": "created",
            "tabular_review_id": review.id,
            "contract_count": len(contract_ids),
            "column_count": len(columns),
            "cell_count": len(cells),
        }

    def _read_table_cells(
        self,
        db: Session,
        *,
        payload: ReadTableCellsInput,
        user: User,
    ) -> dict[str, Any]:
        review = db.get(TabularReview, payload.tabular_review_id)
        if review is None or review.org_id != user.org_id or review.deleted_at is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tabular review not found")
        contract_service = ContractService(db)
        for contract_id in review.source_contract_ids or []:
            contract_service.get_contract_for_user(contract_id=contract_id, user=user)
        columns = db.scalars(
            select(TabularReviewColumn)
            .where(TabularReviewColumn.tabular_review_id == review.id)
            .order_by(TabularReviewColumn.position.asc())
        ).all()
        cells = db.scalars(
            select(TabularReviewCell).where(
                TabularReviewCell.org_id == user.org_id,
                TabularReviewCell.tabular_review_id == review.id,
            )
        ).all()
        return {
            "tabular_review_id": review.id,
            "columns": [{"column_id": column.id, "name": column.name} for column in columns],
            "cells": [
                {
                    "column_id": cell.column_id,
                    "contract_id": cell.contract_id,
                    "status": cell.status,
                    "answer": cell.answer,
                    "confidence": cell.confidence,
                    "citation_count": len(cell.citations or []),
                }
                for cell in cells
            ],
        }

    def _external_share(
        self,
        db: Session,
        *,
        payload: ExternalShareInput,
        user: User,
        session_id: str,
    ) -> dict[str, Any]:
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        version = db.get(ContractVersion, contract.current_authoritative_version_id) if contract.current_authoritative_version_id else None
        token = secrets.token_urlsafe(32)
        expires_at = (
            datetime.now(UTC) + timedelta(days=payload.expires_in_days)
            if payload.expires_in_days
            else None
        )
        share = ContractShare(
            org_id=user.org_id,
            contract_id=contract.id,
            contract_version_id=version.id if version else None,
            token_hash=_hash_secret(token),
            passcode_hash=hash_password(payload.passcode) if payload.passcode else None,
            access_mode=ShareAccessMode.DOWNLOAD_ALLOWED if payload.download_allowed else ShareAccessMode.VIEW_ONLY,
            expires_at=expires_at,
            download_allowed=payload.download_allowed,
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(share)
        db.flush()
        write_audit_log(
            db,
            action="contract.share_created",
            resource_type="contract_share",
            resource_id=share.id,
            org_id=user.org_id,
            actor_user_id=user.id,
            after={
                "contract_id": contract.id,
                "contract_version_id": share.contract_version_id,
                "download_allowed": share.download_allowed,
                "expires_at": share.expires_at.isoformat() if share.expires_at else None,
                "created_by": "assistant_tool",
            },
        )
        write_timeline_event(
            db,
            org_id=user.org_id,
            resource_type="contract",
            resource_id=contract.id,
            event_type="contract.share_created",
            title="Contract share created by assistant",
            actor_user_id=user.id,
            details={"share_id": share.id, "download_allowed": share.download_allowed},
        )
        return {"status": "created", "contract_id": contract.id, "contract_share_id": share.id, "external_share_token": token}

    # ---- Merged tools: each action goes through the handler that always did it ----

    async def _request_workflow(self, db: Session, *, payload: RequestWorkflowInput, user: User) -> dict[str, Any]:
        if payload.action == "start":
            return await self._start_intake_workflow(db, payload=_as(StartIntakeWorkflowInput, payload.model_dump()), user=user)
        if payload.action == "advance":
            return await self._advance_intake_workflow(db, payload=_as(AdvanceIntakeWorkflowInput, payload.model_dump()), user=user)
        from app.workflows.service import WorkflowService

        workflows = WorkflowService(db)
        req = self._resolve_checked(db, payload.request_id, user)
        if payload.action == "list_options":
            suggested = (req.ai_triage or {}).get("flow_suggestion") or {}
            flows = [f for f in workflows.list_flows(org_id=user.org_id) if f.enabled]
            return {"request_ref": req.ref, "suggested_workflow_id": suggested.get("flow_id"),
                    "workflows": [{"workflow_id": f.id, "name": f.name, "description": f.description,
                                   "used_for": (f.criteria or {}).get("used_for") or [],
                                   "steps": [st.get("name") for st in (f.steps or [])]} for f in flows]}
        run = self._latest_run(db, req.id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No workflow is running on this request")
        if payload.action == "return":
            run = await workflows.return_run(run=run, actor=user, note=payload.note)
        else:
            if not (payload.note or "").strip():
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A comment needs its text in note.")
            workflows.add_run_comment(run=run, actor=user, text=payload.note.strip(), idx=run.current_index)
        db.commit()
        return {("returned" if payload.action == "return" else "commented"): True, **self._request_summary(req, run)}

    def _find_user(self, db: Session, who: str, user: User) -> User:
        q = (who or "").strip()
        if q.lower() in ("me", "myself", "i"):
            return user
        target = db.scalar(select(User).where(User.org_id == user.org_id,
                                              or_(User.email.ilike(q), User.full_name.ilike(q))))
        if target is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"No user matching '{who}'")
        return target

    def _find_requests(self, db: Session, *, payload: FindRequestsInput, user: User) -> dict[str, Any]:
        from app.intake.models import IntakeRequest
        from app.intake.service import _accessible, _outside_clearance_cases

        # The same visibility as the intake queue: the legal team sees the pool, others their own requests.
        q = select(IntakeRequest).where(IntakeRequest.org_id == user.org_id, _accessible(user), _outside_clearance_cases())
        if payload.mine:
            q = q.where(IntakeRequest.requester_user_id == user.id)
        if payload.status:
            q = q.where(IntakeRequest.status == payload.status)
        if payload.assignee:
            q = q.where(IntakeRequest.assigned_to_user_id == self._find_user(db, payload.assignee, user).id)
        if payload.q:
            like = f"%{payload.q.strip()}%"
            q = q.where(or_(IntakeRequest.ref.ilike(like), IntakeRequest.subject.ilike(like),
                            IntakeRequest.description.ilike(like)))
        total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = db.scalars(q.order_by(IntakeRequest.created_at.desc()).limit(payload.limit)).all()
        owners = {u.id: u.full_name or u.email for u in db.scalars(select(User).where(
            User.id.in_({r.assigned_to_user_id for r in rows if r.assigned_to_user_id})))}
        return {"count": len(rows), "total": total, "requests": [{
            "ref": r.ref, "type": r.type_label, "subject": r.subject, "status": r.status, "stage": r.stage,
            "priority": r.priority, "owner": owners.get(r.assigned_to_user_id), "link": f"/intake?open={r.id}",
        } for r in rows]}

    def _request_tasks(self, db: Session, *, payload: RequestTasksInput, user: User) -> dict[str, Any]:
        if payload.action == "complete":
            return self._complete_task(db, payload=_as(CompleteTaskInput, payload.model_dump()), user=user)
        from app.intake.schemas import TaskCreateReq
        from app.intake.service import IntakeService

        if not payload.request_id or not (payload.title or "").strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Adding a task needs request_id and title.")
        req = self._resolve_checked(db, payload.request_id, user)
        assignee = self._find_user(db, payload.assignee, user).id if payload.assignee else None
        task = IntakeService(db).create_task(actor=user, request_id=req.id, payload=TaskCreateReq(
            title=payload.title, description=payload.description, assignee_user_id=assignee))
        db.commit()
        return {"added": True, "request_ref": req.ref, "task": task}

    def _get_contract_overview(self, db: Session, *, payload: ContractHandleInput, user: User, session_id: str) -> dict[str, Any]:
        from app.contracts.models import ContractParty, ContractStageHistory
        from app.signatures.models import SignatureRecipient, SignatureRequest

        out = self._get_contract_status(db, payload=payload, user=user, session_id=session_id)
        contract = ContractService(db).get_contract_for_user(contract_id=out["contract_id"], user=user)
        risk = contract_risk(db, contract)
        parties = db.scalars(select(ContractParty).where(ContractParty.contract_id == contract.id,
                                                         ContractParty.org_id == contract.org_id)).all()
        sig = db.scalar(select(SignatureRequest).where(SignatureRequest.contract_id == contract.id)
                        .order_by(SignatureRequest.created_at.desc()))
        signers = db.scalars(select(SignatureRecipient).where(
            SignatureRecipient.signature_request_id == sig.id)).all() if sig else []
        history = db.scalars(select(ContractStageHistory).where(ContractStageHistory.contract_id == contract.id)
                             .order_by(ContractStageHistory.changed_at.desc()).limit(10)).all()
        return {
            **out,
            "risk_drivers": [{"issue": d["issue"], "severity": d["severity"], "conceded": d["conceded"]}
                             for d in (risk.get("drivers") or [])[:5]],
            "key_terms": {
                "contract_type": contract.contract_type, "value": str(contract.value_amount) if contract.value_amount is not None else None,
                "currency": contract.currency, "effective_date": contract.effective_date.isoformat() if contract.effective_date else None,
                "expiration_date": contract.expiration_date.isoformat() if contract.expiration_date else None,
                "governing_law": contract.jurisdiction,
            },
            "parties": [{"name": p.name, "role": p.party_type} for p in parties],
            "signature": {"status": sig.status, "signers": [{"name": r.name, "status": r.status} for r in signers]}
            if sig else None,
            "stage_history": [{"from": h.from_stage, "to": h.to_stage, "at": h.changed_at.isoformat(), "reason": h.reason}
                              for h in history],
            "link": f"/contracts/{contract.id}",
        }

    def _contract_versions(self, db: Session, *, payload: ContractVersionsInput, user: User, session_id: str) -> dict[str, Any]:
        if payload.action == "list":
            return self._list_contract_versions(db, payload=payload, user=user, session_id=session_id)
        if payload.action == "compare":
            return self._compare_contract_versions(db, payload=payload, user=user, session_id=session_id)
        from app.contract_files.routes import restore_contract_version

        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        version_id = payload.version_id
        if not version_id:
            if not payload.version_number:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Say which version to restore (version_number).")
            ids = db.scalars(select(ContractVersion.id).where(
                ContractVersion.contract_id == contract.id, ContractVersion.version_number == payload.version_number)).all()
            if len(ids) != 1:
                return {"restored": False, "reason": f"{'No' if not ids else 'More than one'} version {payload.version_number}: "
                        "list the versions and name it by version_id.", **version_compare.list_versions(db, contract)}
            version_id = ids[0]
        # The page's own restore (contract_file:update, checked before the card), so chat writes the same rows.
        restore_contract_version(contract_id=contract.id, version_id=version_id, db=db,
                                 files_service=ContractFilesService(db), current_user=user)
        db.refresh(contract)
        current = db.get(ContractVersion, contract.current_authoritative_version_id)
        return {"restored": True, "contract_id": contract.id, "current_version_number": current.version_number if current else None,
                "link": f"/contracts/{contract.id}"}

    async def _draft_contract(self, db: Session, *, payload: DraftContractInput, user: User) -> dict[str, Any]:
        problem = _draft_problem(db, payload, user)  # again: the flag may have changed while the card waited
        if problem:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
        if payload.mode == "template":
            return await self._draft_from_template(db, payload=_as(DraftFromTemplateInput, payload.model_dump()), user=user)
        return await self._generate_contract_docx(db, payload=_as(GenerateContractInput, payload.model_dump()), user=user)

    def _review_suggestions(self, db: Session, *, payload: ReviewSuggestionsInput, user: User, session_id: str) -> dict[str, Any]:
        if payload.action == "list":
            return self._list_contract_suggestions(db, payload=payload, user=user, session_id=session_id)
        from app.contract_files.routes import accept_contract_edit, reject_contract_edit
        from app.contract_files.schemas import ContractEditDecisionRequest

        if not payload.suggestion_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Say which suggestion (suggestion_id from list).")
        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        decision = ContractEditDecisionRequest(comment=payload.comment)
        # The Review tab's own accept / reject, so chat runs the same guards and writes the same rows.
        if payload.action == "accept":
            edit = accept_contract_edit(contract_id=contract.id, edit_id=payload.suggestion_id, payload=decision, db=db,
                                        files_service=ContractFilesService(db), playbooks_service=PlaybooksService(db),
                                        current_user=user)
        else:
            edit = reject_contract_edit(contract_id=contract.id, edit_id=payload.suggestion_id, payload=decision, db=db,
                                        playbooks_service=PlaybooksService(db), current_user=user)
        return {"suggestion_id": edit.id, "status": edit.status, "contract_id": contract.id,
                "open_suggestions": open_redline_count(db, contract.id)}

    def _contract_comments(self, db: Session, *, payload: ContractCommentsInput, user: User, session_id: str) -> dict[str, Any]:
        from app.contracts.comments_service import ContractCommentService

        contract = self._resolve_contract(db, payload=payload, user=user, session_id=session_id)
        svc = ContractCommentService(db)
        if payload.action == "add":
            if not (payload.body or "").strip():
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A comment needs its text in body.")
            return self._add_contract_comment(db, payload=AddCommentInput(
                contract_id=contract.id, body=payload.body, visibility=payload.visibility), user=user)
        if payload.action == "resolve":
            if not payload.comment_id:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Say which comment (comment_id from list).")
            done = svc.set_resolved(contract=contract, user=user, comment_id=payload.comment_id, resolved=True)
            return {"resolved": True, "comment_id": done["id"], "contract_id": contract.id}
        rows = svc.list_comments(contract=contract, include_resolved=payload.include_resolved)
        return {"contract_id": contract.id, "count": len(rows), "comments": [{
            "comment_id": c["id"], "author": c["author_name"], "body": c["body"], "visibility": c["visibility"],
            "resolved": c["resolved"], "reply_to": c["parent_comment_id"],
            "at": c["created_at"].isoformat() if c["created_at"] else None,
        } for c in rows[-50:]]}

    def _share_contract(self, db: Session, *, payload: ShareContractInput, user: User, session_id: str) -> dict[str, Any]:
        if payload.audience == "internal" or (payload.request_id and not (payload.contract_handle or payload.contract_id)):
            cid = self._resolve_contract_id(db, request_id=payload.request_id, contract_id=payload.contract_id, user=user) \
                if payload.request_id or payload.contract_id else self._resolve_contract(
                    db, payload=payload, user=user, session_id=session_id).id
            if payload.audience == "internal":
                return self._send_for_negotiation(db, payload=SendForNegotiationInput(
                    contract_id=cid, party="internal", team_id=payload.team_id), user=user)
            payload = payload.model_copy(update={"contract_id": cid, "contract_handle": None})
        out = self._external_share(db, payload=_as(ExternalShareInput, payload.model_dump()), user=user, session_id=session_id)
        db.commit()
        return {**out, "share_link": f"/s/{out['external_share_token']}",
                "note": "Send this link to the counterparty; their returned redline is recorded as the next round."}

    def _tabular_review(self, db: Session, *, payload: TabularReviewToolInput, user: User, session_id: str) -> dict[str, Any]:
        if payload.action == "read":
            return self._read_table_cells(db, payload=_as(ReadTableCellsInput, payload.model_dump()), user=user)
        return self._create_tabular_review(db, payload=_as(TabularReviewInput, payload.model_dump()), user=user,
                                           session_id=session_id)

    def _update_obligation(self, db: Session, *, payload: UpdateObligationInput, user: User) -> dict[str, Any]:
        if payload.action == "complete":
            return self._complete_obligation(db, payload=CompleteObligationInput(obligation_id=payload.obligation_id), user=user)
        from app.obligations.models import Obligation
        from app.obligations.routes import ObligationUpdate
        from app.obligations.service import ObligationsService

        if payload.due_date is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Setting a date needs due_date (YYYY-MM-DD).")
        ob = db.get(Obligation, payload.obligation_id)
        if ob is None or ob.org_id != user.org_id or ob.deleted_at is not None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Obligation not found")
        ContractService(db).get_contract_for_user(contract_id=ob.contract_id, user=user, edit=True)
        # The page's own edit: a person setting the date is a confirmed date.
        done = ObligationsService(db).update_obligation(
            ob=ob, payload=_as(ObligationUpdate, {"due_date": payload.due_date, "confirm": True}), current_user=user)
        return {"updated": True, "obligation_id": ob.id, "due_date": str(done.get("due_date")), "status": done.get("status")}

    def _my_work(self, db: Session, *, payload: MyWorkInput, user: User) -> dict[str, Any]:
        kinds = set(payload.kinds or ("attention", "approvals", "renewals", "tasks", "requests", "notices"))
        out: dict[str, Any] = {"window_days": payload.window_days}
        if "attention" in kinds:
            out["attention"] = self._my_attention_items(db, payload=AttentionItemsInput(window_days=payload.window_days), user=user)
        if "approvals" in kinds:
            out["approvals"] = self._list_my_approvals(db, user=user)
        if "renewals" in kinds:
            out["renewals"] = self._list_renewals(db, payload=ListRenewalsInput(), user=user)
        if kinds & {"tasks", "requests"}:
            from app.intake.service import IntakeService

            mine = IntakeService(db).my_work(user=user)
            if "tasks" in kinds:
                out["tasks"] = [{k: t[k] for k in ("id", "request_id", "title", "status")} for t in mine["my_tasks"][:25]]
            if "requests" in kinds:
                out["assigned_requests"] = [{"ref": r["ref"], "subject": r.get("subject"), "status": r.get("status"),
                                             "stage": r.get("stage"), "link": f"/intake?open={r['id']}"}
                                            for r in mine["my_tickets"][:25]]
        if "notices" in kinds and has_permission(user.permission_values, "notice:assigned"):
            from app.notices import schemas as ns
            from app.notices.service import NoticesService

            res = NoticesService(db).list_notices(user, ns.NoticeListParams(
                sort="deadline", page_size=25, deadline_to=utcnow().date() + timedelta(days=payload.window_days)))
            out["notice_deadlines"] = [_notice_brief(n) for n in res.items[:25]]
        return out

    def _resolve_contract(
        self,
        db: Session,
        *,
        payload: ContractHandleInput,
        user: User,
        session_id: str,
    ) -> Contract:
        contract_id = payload.contract_id
        if payload.contract_handle:
            handle = db.scalar(
                select(AssistantContractHandle).where(
                    AssistantContractHandle.org_id == user.org_id,
                    AssistantContractHandle.session_id == session_id,
                    AssistantContractHandle.handle == payload.contract_handle,
                )
            )
            if handle is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Contract handle not found")
            contract_id = handle.contract_id
        if not contract_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "contract_id or contract_handle is required")
        return ContractService(db).get_contract_for_user(contract_id=contract_id, user=user)


def _playbook_by_ref(db: Session, service: PlaybooksService, *, ref: str, contract: Contract, user: User):
    """'auto' is the playbook that reviews this contract (the workflow's own choice); else an id, else an exact
    name. The model passed a name as the id, the call failed, and the picker's first entry was used instead."""
    ref = (ref or "").strip()
    if ref.lower() in ("", "auto"):
        playbook = service.playbook_for_contract(contract)
        if playbook is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                "No playbook matches this contract's type. Call list_playbooks and ask the user which.")
        return playbook
    by_name = db.scalar(select(Playbook).where(Playbook.org_id == user.org_id, Playbook.deleted_at.is_(None),
                                               func.lower(Playbook.name) == ref.lower()))
    return by_name or service.get_playbook_for_user(playbook_id=ref, user=user)


def _idempotency_key(tool_name: str, session_id: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{tool_name}:{session_id}:{canonical}".encode()).hexdigest()


def _hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _store_docx(
    db: Session, *, org_id: str, user_id: str, filename: str, content: bytes, storage=None
) -> StorageObject:
    storage = storage or storage_service
    stored = storage.save_bytes(
        org_id=org_id,
        filename=filename,
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        content=content,
    )
    storage_object = StorageObject(
        org_id=org_id,
        storage_key=stored.storage_key,
        filename=stored.filename,
        mime_type=stored.mime_type,
        size_bytes=stored.size_bytes,
        sha256_hash=stored.sha256_hash,
        storage_backend=StorageBackend.LOCAL_VOLUME,
        created_by_user_id=user_id,
        updated_by_user_id=user_id,
    )
    db.add(storage_object)
    db.flush()
    return storage_object


def _drafting_assumptions(drafted: Any) -> list[str]:
    """The model's assumptions, blanks dropped: a note for the drafter, never text."""
    return [a.strip() for a in (getattr(drafted, "assumptions", None) or []) if a and a.strip()]


def _render_structured_contract_docx(
    *,
    title: str,
    sections: list[tuple[str, str]],
) -> tuple[str, bytes]:
    """Render an AI-drafted contract (real operative text) into a DOCX and a
    plain-text snapshot used by clause/metadata extraction.

    Assumptions are never rendered: this text is the snapshot clause extraction,
    playbook review and citations read, so anything printed here becomes contract
    terms. Callers hand them to the drafter instead."""
    from docx import Document

    text_parts = [title]
    document = Document()
    document.add_heading(title, level=1)
    for heading, body in sections:
        heading = (heading or "").strip()
        body = (body or "").strip()
        if not body and not heading:
            continue
        if heading:
            document.add_heading(heading, level=2)
            text_parts.append(heading)
        if body:
            for para in body.split("\n\n"):
                para = para.strip()
                if para:
                    document.add_paragraph(para)
            text_parts.append(body)
    buffer = BytesIO()
    document.save(buffer)
    return "\n\n".join(text_parts), buffer.getvalue()


def _find_span(haystack: str, needle: str) -> tuple[int, int] | None:
    """Locate needle in haystack. Exact match first; then a whitespace-tolerant
    match (the model may quote across reflowed line breaks)."""
    if not needle:
        return None
    # Repeated text can't be placed by searching for it: return nothing rather than
    # the first occurrence, so the edit is reported unplaced instead of misplaced.
    exact = haystack.count(needle)
    if exact > 1:
        return None
    if exact == 1:
        i = haystack.find(needle)
        return (i, i + len(needle))
    tokens = needle.split()
    if not tokens:
        return None
    pattern = re.compile(r"\s+".join(re.escape(t) for t in tokens))
    matches = list(pattern.finditer(haystack))
    if len(matches) > 1:
        return None
    if matches:
        return (matches[0].start(), matches[0].end())
    # Fuzzy fallback: the model routinely paraphrases the clause it quotes
    # (drops a word, tweaks punctuation), so exact/whitespace search misses even
    # when the clause is genuinely present. Align to the best real span so the
    # edit anchors instead of being dropped as unlocatable.
    try:
        from rapidfuzz import fuzz

        a = fuzz.partial_ratio_alignment(needle.lower(), haystack.lower())
        if a is not None and a.score >= 82.0:
            return (a.dest_start, a.dest_end)
    except Exception:  # pragma: no cover - rapidfuzz optional / defensive
        pass
    return None


def _without_blanks(suggestions: list[Any]) -> tuple[list[Any], list[str]]:
    """The suggestions whose wording is real contract text, and the blanks of those that were
    dropped (contracts.blanks). A deletion has no wording, so it is never a blank."""
    kept: list[Any] = []
    dropped: list[str] = []
    for s in suggestions:
        found = find_blanks(getattr(s, "replacement_text", None))
        if found:
            dropped.extend(b for b in found if b not in dropped)
        else:
            kept.append(s)
    return kept, dropped


def _blank_refusal(blanks_left: list[str]) -> HTTPException:
    shown = ", ".join(f"\u201c{b}\u201d" for b in blanks_left[:3])
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        f"No wording was proposed: the fix needs a fact only a person can supply ({shown}). "
        "Type it into the clause yourself rather than accept a blank.",
    )


def _anchor_suggestions(source_text: str, suggestions: list[Any]) -> list[dict[str, Any]]:
    """Resolve each AI edit suggestion to a character span in the source so the
    change can be applied — and rendered — at the right place. Overlapping or
    unlocatable edits are kept (for display) but not applied to the text."""
    blocks = split_blocks(source_text)
    anchored: list[dict[str, Any]] = []
    for s in suggestions:
        original = (getattr(s, "original_text", None) or "")
        replacement = getattr(s, "replacement_text", None)
        replacement = "" if replacement is None else replacement
        rec: dict[str, Any] = {
            "edit_type": getattr(s, "edit_type", None) or "replace",
            "original_text": original or None,
            "replacement_text": replacement,
            "rationale": getattr(s, "rationale", None),
            "risk_level": getattr(s, "risk_level", "medium"),
            "citations": [
                c.get("quote") if isinstance(c, dict) else getattr(c, "quote", None)
                for c in (getattr(s, "citations", []) or [])
            ],
            "start": -1,
            "end": -1,
            "matched": False,
            "applied": False,
            "block_id": None,
        }
        rec["citations"] = [q for q in rec["citations"] if q]
        if original == "":
            rec["start"] = rec["end"] = 0
            rec["matched"] = True
        else:
            span = _find_span(source_text, original)
            if span is not None:
                rec["start"], rec["end"] = span
                rec["matched"] = True
                # Anchor the displayed "original" to the real document text at the
                # span (the model may have paraphrased), so the tracked change
                # removes exactly what the reader sees — not a near-quote.
                rec["original_text"] = source_text[span[0] : span[1]]
            elif source_text.count(original) < 2:  # repeated text stays unplaced
                # Quote drifted too far to char-locate. Snap to the clause it
                # belongs to and strike that whole real block — instead of
                # dropping it as unlocatable, which makes _edit_contract raise
                # "couldn't locate specific language" and fail the whole redline.
                block = block_by_id(blocks, anchor_quote(blocks, original))
                if block is not None:
                    i = source_text.find(block.text)
                    if i >= 0:
                        rec["start"], rec["end"] = i, i + len(block.text)
                        rec["matched"] = True
                        rec["original_text"] = block.text
                        rec["block_id"] = block.id
        anchored.append(rec)

    # Mark which matched edits can actually be applied (no overlap, in order).
    cursor = 0
    for rec in sorted(
        [a for a in anchored if a["matched"]], key=lambda a: (a["start"], a["end"])
    ):
        if rec["start"] >= cursor:
            rec["applied"] = True
            cursor = max(cursor, rec["end"])
    return anchored


def _apply_anchored(source_text: str, anchored: list[dict[str, Any]]) -> str:
    """Produce the edited document by applying every applied edit in place."""
    out: list[str] = []
    cursor = 0
    for rec in sorted(
        [a for a in anchored if a.get("applied")], key=lambda a: a["start"]
    ):
        start, end = rec["start"], rec["end"]
        if start < cursor:
            continue
        out.append(source_text[cursor:start])
        out.append(rec.get("replacement_text") or "")
        cursor = end
    out.append(source_text[cursor:])
    return "".join(out)


def _build_redline_docx(
    *,
    title: str,
    base_version_number: int,
    source_text: str,
    anchored: list[dict[str, Any]],
    author: str = "Legal AI Assistant",
    notes: str | None = None,
) -> bytes:
    """Render the full source as a Word document with native tracked changes
    at each edit's true position — deletions struck, insertions marked."""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    document = Document()
    _enable_word_track_revisions(document, OxmlElement=OxmlElement, qn=qn)
    document.add_heading(title, level=1)
    document.add_paragraph(
        f"Tracked-change redline against V{base_version_number}. "
        "Use accept/reject to adopt or close this proposal."
    )
    if notes:
        document.add_heading("Findings", level=2)
        document.add_paragraph(notes)

    nodes: list[tuple[str, str]] = []
    cursor = 0
    for rec in sorted(
        [a for a in anchored if a.get("applied")], key=lambda a: a["start"]
    ):
        start, end = rec["start"], rec["end"]
        if start < cursor:
            continue
        if start > cursor:
            nodes.append(("text", source_text[cursor:start]))
        if rec.get("original_text"):
            nodes.append(("del", rec["original_text"]))
        if rec.get("replacement_text"):
            nodes.append(("ins", rec["replacement_text"]))
        cursor = end
    nodes.append(("text", source_text[cursor:]))

    paragraph = document.add_paragraph()
    revision_id = 1
    for kind, value in nodes:
        if kind == "text":
            blocks = value.split("\n\n")
            for bi, block in enumerate(blocks):
                if bi:
                    paragraph = document.add_paragraph()
                for li, line in enumerate(block.split("\n")):
                    if li:
                        paragraph.add_run().add_break()
                    if line:
                        paragraph.add_run(line)
        elif kind == "del":
            _append_deleted_text(
                paragraph,
                value,
                author=author,
                revision_id=str(revision_id),
                OxmlElement=OxmlElement,
                qn=qn,
            )
            revision_id += 1
        elif kind == "ins":
            _append_inserted_text(
                paragraph,
                value,
                author=author,
                revision_id=str(revision_id),
                OxmlElement=OxmlElement,
                qn=qn,
            )
            revision_id += 1

    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _enable_word_track_revisions(document: Any, *, OxmlElement: Any, qn: Any) -> None:
    settings = document.settings.element
    if settings.find(qn("w:trackRevisions")) is None:
        settings.append(OxmlElement("w:trackRevisions"))


def _append_deleted_text(
    paragraph: Any,
    text: str,
    *,
    author: str,
    revision_id: str,
    OxmlElement: Any,
    qn: Any,
) -> None:
    deletion = OxmlElement("w:del")
    _set_revision_attrs(deletion, author=author, revision_id=revision_id, qn=qn)
    _append_revision_runs(deletion, text, text_tag="w:delText", OxmlElement=OxmlElement)
    paragraph._p.append(deletion)


def _append_inserted_text(
    paragraph: Any,
    text: str,
    *,
    author: str,
    revision_id: str,
    OxmlElement: Any,
    qn: Any,
) -> None:
    insertion = OxmlElement("w:ins")
    _set_revision_attrs(insertion, author=author, revision_id=revision_id, qn=qn)
    _append_revision_runs(insertion, text, text_tag="w:t", OxmlElement=OxmlElement)
    paragraph._p.append(insertion)


def _set_revision_attrs(element: Any, *, author: str, revision_id: str, qn: Any) -> None:
    element.set(qn("w:id"), revision_id)
    element.set(qn("w:author"), author)
    element.set(qn("w:date"), utcnow().replace(microsecond=0).isoformat())


def _append_revision_runs(parent: Any, text: str, *, text_tag: str, OxmlElement: Any) -> None:
    xml_space = "{http://www.w3.org/XML/1998/namespace}space"
    for line_index, line in enumerate(text.splitlines() or [""]):
        if line_index:
            break_run = OxmlElement("w:r")
            break_run.append(OxmlElement("w:br"))
            parent.append(break_run)
        run = OxmlElement("w:r")
        text_element = OxmlElement(text_tag)
        text_element.set(xml_space, "preserve")
        text_element.text = line
        run.append(text_element)
        parent.append(run)


def _safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-._")
    return cleaned[:120] or "contract"


def _like_contains(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


tool_runtime = ToolRuntime()
