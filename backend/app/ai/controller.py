from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai.citations import validate_citations
from app.ai.confirmations import confirmation_details
from app.ai.context import ContractAIContext, build_contract_context, list_contract_handles
from app.ai.gateway import AICallContext, gateway_for
from app.ai.guardrail_service import GuardrailBlocked
from app.ai.models import AICitation, AIConfirmation, AISkillRun
from app.ai.outcomes import SetupError, failure_from_exception
from app.ai.prompt_builder import prompt_builder
from app.ai.prompt_versions import get_active_prompt_bundle
from app.ai.redaction import redact_ai_payload
from app.ai.registry import skill_registry
from app.ai.schemas import (
    CitationInput,
    ClauseExtractionOutput,
    ClauseLabelingOutput,
    ContractMetadataOutput,
)
from app.ai.skill import SkillSpec
from app.ai.tool_policy import flag_value_is_enabled, is_tool_enabled
from app.ai.tool_registry import tool_registry
from app.ai.tool_runtime import tool_runtime
from app.assistant.models import (
    AssistantContractHandle,
    AssistantMessage,
    AssistantRun,
    AssistantToolCall,
)
from app.auth.models import User
from app.contract_brain.models import ClauseExtraction
from app.contract_files.blocks import locate_phrase
from app.contract_files.models import ContractTextSnapshot, ContractVersion
from app.contracts.access import accessible_contract_filter
from app.contracts.models import Contract, ContractParty
from app.core.audit import write_audit_log, write_timeline_event
from app.core.config import settings
from app.core.database import utcnow
from app.core.enums import AISkillRunStatus, AIValidationStatus, AssistantSessionType
from app.core.models import AdminSetting, AICallLog, UsageRecord
from app.core.rbac import has_permission
from app.integrations.claude import ClaudeProvider
from app.integrations.claude import claude_client as _default_claude_client
from app.jobs.models import JobRun

INTERNAL_RESULT_KEYS = {
    "text_snapshot_id",
    "contract_version_id",
    "contract_file_id",
    "storage_object_id",
    "source_version_id",
    "base_version_id",
    "contract_edit_id",
    "current_authoritative_version_id",
    "workflow_id",
    "workflow_run_id",
    "playbook_id",
    "playbook_version_id",
    "playbook_rule_id",
    "playbook_run_id",
    "playbook_deviation_id",
    "approval_request_id",
    "approval_request_ids",
    "signature_request_id",
    "job_id",
    "tabular_review_id",
    "column_id",
    "contract_share_id",
    "external_share_token",
    "tool_call_id",
    "confirmation_id",
}

# Analysis jobs whose result depends only on the snapshot text (and the prompt),
# so a byte-identical earlier snapshot's run can stand in (carry_forward_job).
# Clause jobs run either skill, depending on whether the reader segmented the text.
REUSABLE_JOB_SKILLS: dict[str, tuple[str, ...]] = {
    "metadata_extraction": ("contract_metadata_extraction",),
    "clause_extraction": ("clause_labeling", "clause_extraction"),
    "obligation_extraction": ("obligation_extraction",),
    "renewal_extraction": ("renewal_extraction",),
}


def _is_refusal(exc: Exception) -> bool:
    """A rule said no (HTTP 4xx with a message written for people), as opposed to the tool breaking.
    The chat shows a refusal as "not done", not as a failure: the answer that follows explains it."""
    return isinstance(exc, HTTPException) and isinstance(exc.detail, str) and 400 <= exc.status_code < 500


def _safe_tool_error(exc: Exception) -> str:
    if isinstance(exc, HTTPException) and isinstance(exc.detail, str):
        return exc.detail
    if isinstance(exc, ValidationError):
        return "Tool input validation failed"
    return "Tool execution failed"


# Contract fields the metadata extractor may fill. risk_level is deliberately absent.
AI_FILLABLE_CONTRACT_FIELDS = (
    "contract_type", "counterparty_name", "jurisdiction", "value_amount",
    "currency", "effective_date", "expiration_date",
)


class AIController:
    """Stateless singleton: `db` is always passed per method call, never
    stored. Part of the DI migration (see backend/DI_MIGRATION.md) — this
    constructor accepts the `claude_client` this file used to import and
    call as a bare module singleton, defaulting to that same singleton
    unchanged."""

    def __init__(self, *, claude_client: ClaudeProvider | None = None):
        self.claude_client = claude_client or _default_claude_client

    async def run_job_skill(
        self,
        db: Session,
        *,
        job: JobRun,
        skill_name: str,
        input_payload: dict[str, Any],
    ) -> BaseModel:
        return await self.run_structured_skill(
            db,
            skill_name=skill_name,
            org_id=job.org_id,
            created_by_user_id=job.created_by_user_id,
            input_payload=input_payload,
            resource_type=job.resource_type,
            resource_id=job.resource_id,
            job_id=job.id,
        )

    def carry_forward_job(self, db: Session, *, job: JobRun) -> str | None:
        """Satisfy an analysis job from an earlier snapshot of the SAME contract
        whose text is byte-identical, instead of paying the model again for the
        same answer (a signed copy, a no-op editor save, an unchanged counterparty
        return). Returns the donor snapshot id when carried, else None (run as usual).

        The donor is the newest run of the job's skill on same-text snapshots, whatever
        its status, and it is reused only if it succeeded under today's prompt, model and
        skill version: anything else must re-run. (Taking the newest SUCCEEDED run instead
        would also copy the rows of a later needs_review run on the same snapshot.) Clause
        jobs copy the donor snapshot's rows onto this version through _replace_clauses (its
        current-version and empty-result guards still apply). Metadata, obligations and
        renewals are contract-level: the donor's stored answer is written again through the
        normal path, because the text in between may have changed those values (a restore,
        or an edit back to old wording). Does not commit — the caller marks the job and
        commits.

        ponytail: a donor whose job is still running isn't found, so the second
        job pays once. Waiting on/re-queueing behind the in-flight job if it matters."""
        skills = REUSABLE_JOB_SKILLS.get(job.job_type)
        meta = job.metadata_json or {}
        if not skills or not meta.get("text_snapshot_id"):
            return None
        snapshot = db.get(ContractTextSnapshot, meta["text_snapshot_id"])
        if snapshot is None or snapshot.org_id != job.org_id or snapshot.contract_id != job.resource_id:
            return None
        donor = db.scalar(
            select(AISkillRun)
            .join(ContractTextSnapshot, ContractTextSnapshot.id == AISkillRun.text_snapshot_id)
            .where(
                AISkillRun.org_id == job.org_id,
                AISkillRun.contract_id == snapshot.contract_id,
                AISkillRun.skill_name.in_(skills),
                ContractTextSnapshot.org_id == job.org_id,
                ContractTextSnapshot.contract_id == snapshot.contract_id,
                ContractTextSnapshot.id != snapshot.id,
                ContractTextSnapshot.text == snapshot.text,
            )
            .order_by(AISkillRun.created_at.desc())
            .limit(1)
        )
        if donor is None or donor.status != AISkillRunStatus.SUCCEEDED:
            return None
        spec = skill_registry.get(donor.skill_name)
        active = get_active_prompt_bundle(
            db,
            org_id=job.org_id,
            prompt_key=spec.prompt_key,
            default_version=spec.prompt_version,
            model_config={"temperature": spec.temperature, "max_tokens": spec.max_tokens},
        )
        if (
            donor.prompt_hash != active.prompt_hash
            or donor.model != active.model_name
            or donor.skill_version != spec.version
        ):
            return None
        contract = db.get(Contract, snapshot.contract_id)
        version = db.get(ContractVersion, snapshot.contract_version_id)
        if contract is None or version is None:
            return None
        if job.job_type == "clause_extraction":
            # The newest succeeded run on that snapshot wrote the rows created
            # since it started (a failed run rolls back and writes none).
            rows = [
                {"clause_type": c.clause_type, "heading": c.heading, "text": c.text,
                 "start_char": c.start_char, "end_char": c.end_char, "confidence": c.confidence}
                for c in db.scalars(
                    select(ClauseExtraction)
                    .where(
                        ClauseExtraction.org_id == job.org_id,
                        ClauseExtraction.contract_id == snapshot.contract_id,
                        ClauseExtraction.text_snapshot_id == donor.text_snapshot_id,
                        ClauseExtraction.created_at >= donor.started_at,
                    )
                    .order_by(ClauseExtraction.start_char.asc().nulls_last(), ClauseExtraction.created_at)
                ).all()
            ]
            if not rows:
                # The donor's clauses were never kept (its version stopped being
                # current mid-run), so there is nothing to carry: pay.
                return None
            self._replace_clauses(
                db,
                rows=rows,
                context=SimpleNamespace(contract=contract, version=version, snapshot=snapshot),
                created_by_user_id=job.created_by_user_id,
            )
        else:
            if not donor.output_payload:
                return None
            self._persist_skill_output(
                db,
                spec=spec,
                output=spec.output_model.model_validate(donor.output_payload),
                contract_context=SimpleNamespace(contract=contract, version=version, snapshot=snapshot),
                created_by_user_id=job.created_by_user_id,
                request_id=None,
                skill_run=donor,
                ai_call_log=None,
            )
        write_timeline_event(
            db,
            org_id=job.org_id,
            resource_type=job.resource_type or "contract",
            resource_id=job.resource_id,
            event_type="ai.skill_succeeded",
            title=f"AI skill completed: {donor.skill_name} (text unchanged — earlier result reused)",
            actor_user_id=job.created_by_user_id,
            job_id=job.id,
            details={"carried_from_snapshot_id": donor.text_snapshot_id, "donor_skill_run_id": donor.id},
        )
        return donor.text_snapshot_id

    @staticmethod
    def _load_session_history(
        db: Session,
        *,
        session_id: str,
        exclude_message_id: str | None,
        max_messages: int = 20,
        max_chars: int = 24000,
    ) -> list[dict[str, Any]]:
        """Prior user/assistant turns for this session, as Claude messages.

        Replaying these gives the assistant in-session conversational memory —
        without it every turn starts cold. Bounded by turn count and a character
        budget so long chats stay cheap. Tool-call blocks are intentionally NOT
        replayed: the assistant's text answer already summarises them, and
        partial tool_use/tool_result blocks would break the provider contract.
        """
        # Fetch only the most recent rows (DESC + LIMIT), then re-sort ASC for
        # turn-building below — without the LIMIT, a long-running session
        # re-pulled and re-processed its ENTIRE message history every single
        # turn just to keep the last `max_messages`. Over-fetch 4x max_messages
        # so same-role merges below still have enough rows to reach a full,
        # validly-alternating window.
        rows = list(
            reversed(
                db.scalars(
                    select(AssistantMessage)
                    .where(
                        AssistantMessage.session_id == session_id,
                        AssistantMessage.role.in_(["user", "assistant"]),
                        AssistantMessage.id != exclude_message_id,
                    )
                    .order_by(AssistantMessage.created_at.desc())
                    .limit(max_messages * 4)
                ).all()
            )
        )

        # Collapse consecutive same-role turns so the sequence strictly
        # alternates (the provider rejects two user or two assistant turns
        # in a row).
        turns: list[dict[str, Any]] = []
        for row in rows:
            content = (row.content or "").strip()
            if not content:
                continue
            if turns and turns[-1]["role"] == row.role:
                turns[-1]["content"] += "\n\n" + content
            else:
                turns.append({"role": row.role, "content": content})

        # Must start with a user turn and end with an assistant turn so the
        # caller can append the new user turn and keep valid alternation.
        while turns and turns[0]["role"] != "user":
            turns.pop(0)
        while turns and turns[-1]["role"] != "assistant":
            turns.pop()

        # Keep the most recent turns, within both budgets.
        if len(turns) > max_messages:
            turns = turns[-max_messages:]
        total = 0
        kept: list[dict[str, Any]] = []
        for turn in reversed(turns):
            total += len(turn["content"])
            if kept and total > max_chars:
                break
            kept.append(turn)
        kept.reverse()
        while kept and kept[0]["role"] != "user":
            kept.pop(0)
        return kept

    async def stream_assistant_run(
        self,
        db: Session,
        *,
        user: User,
        org_id: str,
        created_by_user_id: str,
        session_id: str,
        assistant_run_id: str,
        message: str,
        request_id: str | None,
        contract_id: str | None = None,
        contract_ids: list[str] | None = None,
        session_type: str | None = None,
    ):
        spec = skill_registry.get("assistant_streaming")
        model_config = {"temperature": spec.temperature, "max_tokens": spec.max_tokens}
        prompt_bundle = get_active_prompt_bundle(
            db,
            org_id=org_id,
            prompt_key=spec.prompt_key,
            default_version=spec.prompt_version,
            model_config=model_config,
        )
        handles = list_contract_handles(db, session_id=session_id)
        tools = self._assistant_tool_schemas(db, user=user)
        skill_run = AISkillRun(
            org_id=org_id,
            skill_name=spec.name,
            skill_version=spec.version,
            execution_mode=spec.execution_mode,
            status=AISkillRunStatus.RUNNING,
            resource_type="assistant_session",
            resource_id=session_id,
            session_id=session_id,
            assistant_run_id=assistant_run_id,
            prompt_key=prompt_bundle.prompt_key,
            prompt_version=prompt_bundle.version,
            prompt_hash=prompt_bundle.prompt_hash,
            model=prompt_bundle.model_name,
            model_config_hash=prompt_bundle.model_config_hash,
            input_payload={
                "message": message,
                "contract_id": contract_id,
                "contract_ids": contract_ids or [],
                "handles": handles,
            },
            started_at=utcnow(),
            created_by_user_id=created_by_user_id,
            updated_by_user_id=created_by_user_id,
        )
        db.add(skill_run)
        db.flush()
        db.commit()

        contract_summaries = self._contract_context_summaries(db, user=user, org_id=org_id, handles=handles)
        contract_inventory, contract_total = self._contract_inventory(db, user=user)
        # Prior conversation turns give the assistant in-session memory. The
        # current user message was already persisted by the route, so exclude it
        # to avoid duplicating it (the enriched current turn is appended below).
        run_row = db.get(AssistantRun, assistant_run_id)
        history = self._load_session_history(
            db,
            session_id=session_id,
            exclude_message_id=getattr(run_row, "user_message_id", None),
        )
        # Shared agent memory: what earlier agents/turns already established this
        # session, injected so the model and its sub-agents build on prior work
        # instead of re-reading or re-deriving it.
        from app.ai.blackboard import render_blackboard

        blackboard_text = render_blackboard(db, session_id=session_id)
        messages: list[dict[str, Any]] = [
            *history,
            {
                "role": "user",
                "content": self._assistant_user_prompt(
                    message=message,
                    contract_id=contract_id,
                    contract_ids=contract_ids or [],
                    handles=handles,
                    contract_summaries=contract_summaries,
                    contract_inventory=contract_inventory,
                    contract_total=contract_total,
                    blackboard=blackboard_text,
                    session_type=session_type,
                ),
            },
        ]
        final_answer_parts: list[str] = []
        tool_results: list[dict[str, Any]] = []

        try:
            for iteration in range(settings.ai_max_tool_iterations):
                # One model round through the AI gateway (feature "assistant_streaming"):
                # same system prompt (shared legal prompt + the assistant's own, passed as
                # system_context), budget and tools; it records the round in the AI ledger
                # on this session, which this loop commits.
                provider_response = None
                async for chunk in gateway_for(self.claude_client).stream(
                    db,
                    "assistant_streaming",
                    ctx=AICallContext(
                        org_id=org_id,
                        user_id=created_by_user_id,
                        resource=("assistant_session", session_id),
                        request_id=request_id,
                        session_id=session_id,
                        assistant_run_id=assistant_run_id,
                        skill_run_id=skill_run.id,
                    ),
                    messages=messages,
                    tools=tools,
                    system_context=prompt_bundle.skill_prompt,
                    log_input=skill_run.input_payload,
                    prompt=prompt_bundle,
                    record_on=db,
                    # Guardrails at the LLM level: the gateway checks the question before the first round
                    # and each round's text before it is shown.
                    user_text_message=message,
                    check_question=iteration == 0,
                ):
                    if chunk["type"] == "text_delta":
                        final_answer_parts.append(chunk["text"])
                        yield {"event": "message_delta", "payload": {"text": chunk["text"]}}
                    else:
                        provider_response = chunk["response"]
                self._record_usage(
                    db,
                    org_id=org_id,
                    created_by_user_id=created_by_user_id,
                    resource_type="assistant_session",
                    resource_id=session_id,
                    token_usage=provider_response.token_usage,
                    skill_run=skill_run,
                )
                db.commit()
                if not provider_response.tool_use_blocks:
                    skill_run.status = AISkillRunStatus.SUCCEEDED
                    skill_run.validation_status = AIValidationStatus.VALID
                    skill_run.output_payload = {
                        "answer": "".join(final_answer_parts),
                        "tool_results": tool_results,
                    }
                    skill_run.finished_at = utcnow()
                    db.commit()
                    return

                messages.append({"role": "assistant", "content": provider_response.content_blocks})
                tool_result_blocks = []
                for tool_use in provider_response.tool_use_blocks:
                    tool_name = tool_use.get("name")
                    tool_input = tool_use.get("input") or {}
                    yield {
                        "event": "tool_started",
                        "payload": {"tool_name": tool_name, "tool_use_id": tool_use.get("id")},
                    }
                    try:
                        result = await tool_runtime.execute(
                            db,
                            tool_name=tool_name,
                            tool_input=tool_input,
                            user=user,
                            session_id=session_id,
                            assistant_run_id=assistant_run_id,
                            provider_tool_use_id=tool_use.get("id"),
                            provider_state={
                                "schema_version": 1,
                                "pending_tool_use": tool_use,
                                "messages": messages,
                                "skill_run_id": skill_run.id,
                            },
                        )
                        db.commit()
                        if result.get("confirmation_required"):
                            run = db.get(AssistantRun, assistant_run_id)
                            if run is not None:
                                run.status = "waiting_confirmation"
                                run.provider_state = {
                                    "schema_version": 1,
                                    "pending_tool_use": tool_use,
                                    "messages": messages,
                                    "done_results": list(tool_result_blocks),
                                    "skill_run_id": skill_run.id,
                                    "confirmation_id": result.get("confirmation_id"),
                                }
                            skill_run.status = AISkillRunStatus.WAITING_CONFIRMATION
                            skill_run.validation_status = AIValidationStatus.NOT_VALIDATED
                            skill_run.output_payload = {
                                "status": "waiting_confirmation",
                                "tool_name": tool_name,
                                "tool_call_id": result.get("tool_call_id"),
                                "confirmation_id": result.get("confirmation_id"),
                            }
                            skill_run.finished_at = utcnow()
                            db.commit()
                            yield {
                                "event": "confirmation_required",
                                "payload": {
                                    "tool_name": tool_name,
                                    "tool_call_id": result.get("tool_call_id"),
                                    "confirmation_id": result.get("confirmation_id"),
                                    "assistant_run_id": assistant_run_id,
                                    "details": _card_details(result, tool_use.get("input")),
                                },
                            }
                            return
                        tool_results.append({"tool_name": tool_name, "result": result})
                        # Post the result to the shared blackboard so later
                        # agents/turns can build on it (research → drafting →
                        # review all read the same board).
                        try:
                            from app.ai.blackboard import finding_from_tool, record_finding

                            finding = finding_from_tool(tool_name, result)
                            if finding is not None:
                                agent, summary, f_cid, f_ref, f_cites = finding
                                record_finding(
                                    db,
                                    session_id=session_id,
                                    agent=agent,
                                    summary=summary,
                                    contract_id=f_cid,
                                    ref=f_ref,
                                    citations=f_cites,
                                )
                                db.commit()
                        except Exception:  # pragma: no cover - memory is best-effort
                            import logging

                            logging.getLogger(__name__).debug(
                                "blackboard record failed", exc_info=True
                            )
                        yield {
                            "event": "tool_finished",
                            "payload": {"tool_name": tool_name, "tool_use_id": tool_use.get("id"), "result": result},
                        }
                        tool_result_blocks.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": tool_use.get("id"),
                                "content": self._json_tool_result(
                                    self._model_safe_result(
                                        db,
                                        value=result,
                                        org_id=org_id,
                                        session_id=session_id,
                                        user_id=created_by_user_id,
                                    )
                                ),
                            }
                        )
                    except Exception as exc:
                        db.commit()
                        safe_error = _safe_tool_error(exc)
                        error_result = {"error": safe_error, "tool_name": tool_name}
                        tool_results.append(error_result)
                        yield {
                            "event": "tool_finished",
                            "payload": {
                                "tool_name": tool_name,
                                "tool_use_id": tool_use.get("id"),
                                "error": safe_error,
                                "refused": _is_refusal(exc),
                            },
                        }
                        tool_result_blocks.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": tool_use.get("id"),
                                "content": self._json_tool_result(
                                    self._model_safe_result(
                                        db,
                                        value=error_result,
                                        org_id=org_id,
                                        session_id=session_id,
                                        user_id=created_by_user_id,
                                    )
                                ),
                                "is_error": True,
                            }
                        )
                messages.append({"role": "user", "content": tool_result_blocks})

            raise RuntimeError("Assistant tool loop exceeded maximum iterations")
        except GuardrailBlocked as blocked:
            # A refused question is an answer, not a failure: the chat shows the refusal like any reply.
            self._keep_refused_question_out_of_history(db, assistant_run_id=assistant_run_id, rail=blocked.rail)
            skill_run.status = AISkillRunStatus.SUCCEEDED
            skill_run.validation_status = AIValidationStatus.VALID
            skill_run.output_payload = {"answer": blocked.detail, "refused": True}
            skill_run.finished_at = utcnow()
            db.commit()
            yield {"event": "message_delta", "payload": {"text": blocked.detail}}
            return
        except Exception:
            skill_run.status = AISkillRunStatus.FAILED
            skill_run.validation_status = AIValidationStatus.INVALID
            skill_run.finished_at = utcnow()
            db.commit()
            raise

    @staticmethod
    def _keep_refused_question_out_of_history(db: Session, *, assistant_run_id: str, rail: str | None) -> None:
        """A question refused because it contained sensitive data is saved as a placeholder, never as written."""
        if not (rail or "").startswith("detect sensitive data"):
            return
        run = db.get(AssistantRun, assistant_run_id)
        message = db.get(AssistantMessage, run.user_message_id) if run is not None and run.user_message_id else None
        if message is not None:
            message.content = "[Question not stored: it contained sensitive data.]"

    async def resume_assistant_run(
        self,
        db: Session,
        *,
        user: User,
        assistant_run_id: str,
        confirmation_id: str | None = None,
        request_id: str | None = None,
    ):
        run = db.get(AssistantRun, assistant_run_id)
        if run is None or run.org_id != user.org_id:
            raise RuntimeError("Assistant run not found")
        provider_state = dict(run.provider_state or {})
        resolved_confirmation_id = confirmation_id or provider_state.get("confirmation_id")
        if not resolved_confirmation_id:
            raise RuntimeError("No confirmation is available to resume")
        confirmation = db.get(AIConfirmation, resolved_confirmation_id)
        if confirmation is None or confirmation.org_id != user.org_id:
            raise RuntimeError("Confirmation not found")
        if confirmation.status != "confirmed":
            raise RuntimeError("Confirmation must be confirmed before resume")
        tool_call = db.get(AssistantToolCall, confirmation.tool_call_id)
        if tool_call is None or tool_call.org_id != user.org_id:
            raise RuntimeError("Tool call not found")
        spec = skill_registry.get("assistant_streaming")
        skill_run = (
            db.get(AISkillRun, provider_state.get("skill_run_id"))
            if provider_state.get("skill_run_id")
            else None
        )
        prompt_bundle = get_active_prompt_bundle(
            db,
            org_id=user.org_id,
            prompt_key=skill_run.prompt_key if skill_run else spec.prompt_key,
            default_version=skill_run.prompt_version if skill_run else spec.prompt_version,
            model_config={"temperature": spec.temperature, "max_tokens": spec.max_tokens},
        )
        if skill_run is None:
            # No skill run was carried in provider_state; create one so the
            # resumed Claude call is still logged (every call must be logged).
            skill_run = AISkillRun(
                org_id=user.org_id,
                skill_name=spec.name,
                skill_version=spec.version,
                execution_mode=spec.execution_mode,
                status=AISkillRunStatus.RUNNING,
                resource_type="assistant_session",
                resource_id=run.session_id,
                session_id=run.session_id,
                assistant_run_id=assistant_run_id,
                prompt_key=prompt_bundle.prompt_key,
                prompt_version=prompt_bundle.version,
                prompt_hash=prompt_bundle.prompt_hash,
                model=prompt_bundle.model_name,
                model_config_hash=prompt_bundle.model_config_hash,
                input_payload={"resumed_confirmation_id": confirmation.id},
                started_at=utcnow(),
                created_by_user_id=user.id,
                updated_by_user_id=user.id,
            )
            db.add(skill_run)
            db.flush()
        else:
            skill_run.status = AISkillRunStatus.RUNNING
            skill_run.finished_at = None

        yield {
            "event": "tool_started",
            "payload": {"tool_name": tool_call.tool_name, "tool_use_id": tool_call.provider_tool_use_id},
        }
        result = await tool_runtime.execute_confirmed(db, confirmation=confirmation, user=user)
        write_audit_log(
            db,
            action="assistant.confirmation_executed",
            resource_type="ai_confirmation",
            resource_id=confirmation.id,
            org_id=user.org_id,
            actor_user_id=user.id,
            after={
                "tool_name": tool_call.tool_name,
                "tool_call_id": tool_call.id,
                "assistant_run_id": assistant_run_id,
            },
        )
        db.commit()
        yield {
            "event": "tool_finished",
            "payload": {
                "tool_name": tool_call.tool_name,
                "tool_use_id": tool_call.provider_tool_use_id,
                "result": result,
            },
        }

        messages = list(provider_state.get("messages") or [])
        pending_tool_use = provider_state.get("pending_tool_use") or {}
        confirmed_block = {
            "type": "tool_result",
            "tool_use_id": pending_tool_use.get("id") or tool_call.provider_tool_use_id,
            "content": self._json_tool_result(
                self._model_safe_result(
                    db,
                    value=result,
                    org_id=user.org_id,
                    session_id=run.session_id,
                    user_id=user.id,
                )
            ),
        }
        # Claude needs a result for EVERY tool_use of its last turn. Siblings that ran
        # before the confirmation kept theirs (done_results); any that never ran get a
        # plain "not run" so the history stays valid (old runs lack done_results).
        answered = [*(provider_state.get("done_results") or []), confirmed_block]
        have = {b["tool_use_id"] for b in answered}
        last = messages[-1] if messages else {}
        for block in last.get("content") or [] if isinstance(last.get("content"), list) else []:
            if block.get("type") == "tool_use" and block.get("id") not in have:
                answered.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block["id"],
                        "content": "Not run: another step in this turn was waiting for the user's confirmation. Call it again if it is still needed.",
                        "is_error": True,
                    }
                )
        messages.append({"role": "user", "content": answered})

        final_answer_parts: list[str] = []
        try:
            for _iteration in range(settings.ai_max_tool_iterations):
                # One model round through the AI gateway (feature "assistant_streaming"):
                # same system prompt (shared legal prompt + the assistant's own, passed as
                # system_context), budget and tools; it records the round in the AI ledger
                # on this session, which this loop commits.
                provider_response = None
                async for chunk in gateway_for(self.claude_client).stream(
                    db,
                    "assistant_streaming",
                    ctx=AICallContext(
                        org_id=user.org_id,
                        user_id=user.id,
                        resource=("assistant_session", run.session_id),
                        request_id=request_id,
                        session_id=run.session_id,
                        assistant_run_id=assistant_run_id,
                        skill_run_id=skill_run.id,
                    ),
                    messages=messages,
                    tools=self._assistant_tool_schemas(db, user=user),
                    system_context=prompt_bundle.skill_prompt,
                    log_input=skill_run.input_payload,
                    prompt=prompt_bundle,
                    record_on=db,
                    check_question=False,
                ):
                    if chunk["type"] == "text_delta":
                        final_answer_parts.append(chunk["text"])
                        yield {"event": "message_delta", "payload": {"text": chunk["text"]}}
                    else:
                        provider_response = chunk["response"]
                self._record_usage(
                    db,
                    org_id=user.org_id,
                    created_by_user_id=user.id,
                    resource_type="assistant_session",
                    resource_id=run.session_id,
                    token_usage=provider_response.token_usage,
                    skill_run=skill_run,
                )
                db.commit()
                if not provider_response.tool_use_blocks:
                    skill_run.status = AISkillRunStatus.SUCCEEDED
                    skill_run.validation_status = AIValidationStatus.VALID
                    skill_run.output_payload = {
                        "answer": "".join(final_answer_parts),
                        "confirmed_tool_result": result,
                    }
                    skill_run.finished_at = utcnow()
                    run.status = "succeeded"
                    run.provider_state = {**provider_state, "resumed_at": utcnow().isoformat()}
                    run.completed_at = utcnow()
                    db.commit()
                    return
                messages.append({"role": "assistant", "content": provider_response.content_blocks})
                tool_result_blocks = []
                for tool_use in provider_response.tool_use_blocks:
                    tool_name = tool_use.get("name")
                    tool_input = tool_use.get("input") or {}
                    yield {
                        "event": "tool_started",
                        "payload": {"tool_name": tool_name, "tool_use_id": tool_use.get("id")},
                    }
                    try:
                        loop_result = await tool_runtime.execute(
                            db,
                            tool_name=tool_name,
                            tool_input=tool_input,
                            user=user,
                            session_id=run.session_id,
                            assistant_run_id=assistant_run_id,
                            provider_tool_use_id=tool_use.get("id"),
                            provider_state={
                                "schema_version": 1,
                                "pending_tool_use": tool_use,
                                "messages": messages,
                                "skill_run_id": skill_run.id,
                            },
                        )
                        db.commit()
                        if loop_result.get("confirmation_required"):
                            run.status = "waiting_confirmation"
                            run.provider_state = {
                                "schema_version": 1,
                                "pending_tool_use": tool_use,
                                "messages": messages,
                                "done_results": list(tool_result_blocks),
                                "skill_run_id": skill_run.id,
                                "confirmation_id": loop_result.get("confirmation_id"),
                            }
                            skill_run.status = AISkillRunStatus.WAITING_CONFIRMATION
                            skill_run.finished_at = utcnow()
                            db.commit()
                            yield {
                                "event": "confirmation_required",
                                "payload": {
                                    "tool_name": tool_name,
                                    "tool_call_id": loop_result.get("tool_call_id"),
                                    "confirmation_id": loop_result.get("confirmation_id"),
                                    "assistant_run_id": assistant_run_id,
                                    "details": _card_details(loop_result, tool_use.get("input")),
                                },
                            }
                            return
                        yield {
                            "event": "tool_finished",
                            "payload": {"tool_name": tool_name, "tool_use_id": tool_use.get("id"), "result": loop_result},
                        }
                        tool_result_blocks.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": tool_use.get("id"),
                                "content": self._json_tool_result(
                                    self._model_safe_result(
                                        db,
                                        value=loop_result,
                                        org_id=user.org_id,
                                        session_id=run.session_id,
                                        user_id=user.id,
                                    )
                                ),
                            }
                        )
                    except Exception as exc:
                        db.commit()
                        safe_error = _safe_tool_error(exc)
                        error_result = {"error": safe_error, "tool_name": tool_name}
                        yield {
                            "event": "tool_finished",
                            "payload": {
                                "tool_name": tool_name,
                                "tool_use_id": tool_use.get("id"),
                                "error": safe_error,
                                "refused": _is_refusal(exc),
                            },
                        }
                        tool_result_blocks.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": tool_use.get("id"),
                                "content": self._json_tool_result(
                                    self._model_safe_result(
                                        db,
                                        value=error_result,
                                        org_id=user.org_id,
                                        session_id=run.session_id,
                                        user_id=user.id,
                                    )
                                ),
                                "is_error": True,
                            }
                        )
                messages.append({"role": "user", "content": tool_result_blocks})
            raise RuntimeError("Assistant tool loop exceeded maximum iterations")
        except Exception:
            skill_run.status = AISkillRunStatus.FAILED
            skill_run.validation_status = AIValidationStatus.INVALID
            skill_run.finished_at = utcnow()
            run.status = "failed"
            db.commit()
            raise

    def _assistant_tool_schemas(self, db: Session, *, user: User) -> list[dict[str, Any]]:
        tools = []
        for tool in tool_registry.all():
            # F-04: honor the DB-backed feature flag, not just the static default,
            # so disabled tools are never advertised to Claude.
            if not is_tool_enabled(db, org_id=user.org_id, spec=tool):
                continue
            if not has_permission(user.permission_values, tool.required_permission):
                continue
            tools.append(
                {
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": tool.input_model.model_json_schema(),
                }
            )
        return tools

    def _assistant_user_prompt(
        self,
        *,
        message: str,
        contract_id: str | None,
        contract_ids: list[str],
        handles: list[dict[str, Any]],
        contract_summaries: list[dict[str, Any]] | None = None,
        contract_inventory: list[dict[str, Any]] | None = None,
        contract_total: int | None = None,
        blackboard: str = "",
        session_type: str | None = None,
    ) -> str:
        safe_handles = [{"handle": h.get("handle")} for h in handles]
        scope = {
            "primary_contract_handle": _handle_for_contract_id(contract_id, handles),
            "contract_handles": [
                handle
                for contract in contract_ids
                if (handle := _handle_for_contract_id(contract, handles))
            ],
        }
        # The list below is capped, so it must never read as the whole book: counts and
        # filtered lists come from query_contracts, which checks every contract.
        shown = len(contract_inventory or [])
        total = shown if contract_total is None else contract_total
        inventory_heading = (
            f"The {shown} most recent of the user's {total} contracts (not the full list — use "
            "query_contracts for counts and lists;"
            if total > shown
            else f"The user's {total} contracts (use query_contracts for counts and filtered lists;"
        )
        parts = [
            f"User message:\n{message}",
            _SESSION_CONTEXT.get(session_type or "", ""),  # filtered out below when empty
            blackboard,  # shared agent memory — filtered out below when empty
            "Available contract handles for tool use:",
            self._json_tool_result(safe_handles),
            "Session scope:",
            self._json_tool_result(scope),
            "Contract status context:",
            self._json_tool_result(contract_summaries or []),
            (
                f"{inventory_heading} resolve a name with find_contracts to get a handle; "
                "use my_work for what-needs-attention questions and list_obligations "
                "for due-date questions):"
            ),
            self._json_tool_result(contract_inventory or []),
            "Use tools when contract data is needed. Use handles like contract-0 in tool inputs.",
        ]
        return "\n\n".join(part for part in parts if part)

    def _contract_inventory(self, db: Session, *, user: User) -> tuple[list[dict[str, Any]], int]:
        """The 60 newest contracts the user can open (a compact list), and how many they can open."""
        from sqlalchemy import select as _select

        from app.contracts.models import Contract as _Contract

        open_to_user = (
            _Contract.org_id == user.org_id,
            _Contract.deleted_at.is_(None),
            accessible_contract_filter(user),
        )
        rows = db.scalars(
            _select(_Contract).where(*open_to_user).order_by(_Contract.created_at.desc()).limit(60)
        ).all()
        total = db.scalar(_select(func.count()).select_from(_Contract).where(*open_to_user)) or 0
        return [
            {
                "contract_id": c.id,
                "title": c.title,
                "counterparty": c.counterparty_name,
                "stage": c.lifecycle_stage,
            }
            for c in rows
        ], total

    def _handle_for_contract(
        self,
        db: Session,
        *,
        org_id: str,
        session_id: str,
        contract_id: str,
        user_id: str | None,
    ) -> str:
        existing = db.scalar(
            select(AssistantContractHandle).where(
                AssistantContractHandle.org_id == org_id,
                AssistantContractHandle.session_id == session_id,
                AssistantContractHandle.contract_id == contract_id,
            )
        )
        if existing is not None:
            return existing.handle
        count = len(
            db.scalars(
                select(AssistantContractHandle).where(
                    AssistantContractHandle.org_id == org_id,
                    AssistantContractHandle.session_id == session_id,
                )
            ).all()
        )
        handle_value = f"contract-{count}"
        db.add(
            AssistantContractHandle(
                org_id=org_id,
                session_id=session_id,
                contract_id=contract_id,
                handle=handle_value,
                created_by_user_id=user_id,
                updated_by_user_id=user_id,
            )
        )
        db.flush()
        return handle_value

    def _contract_context_summaries(
        self,
        db: Session,
        *,
        user: User | None,
        org_id: str,
        handles: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        summaries = []
        for handle in handles:
            contract_id = handle.get("contract_id")
            if not contract_id:
                continue
            contract = db.get(Contract, contract_id)
            if contract is None or contract.org_id != org_id or contract.deleted_at is not None:
                continue
            try:
                ctx = build_contract_context(db, user=user, org_id=org_id, contract_id=contract_id)
            except Exception:
                ctx = None
            parties = db.scalars(
                select(ContractParty).where(
                    ContractParty.org_id == org_id,
                    ContractParty.contract_id == contract_id,
                )
            ).all()
            clause_types: list[str] = []
            if ctx is not None and ctx.version is not None:
                rows = db.scalars(
                    select(ClauseExtraction.clause_type).where(
                        ClauseExtraction.contract_id == contract_id,
                        ClauseExtraction.contract_version_id == ctx.version.id,
                        ClauseExtraction.is_stale.is_(False),
                    )
                ).all()
                clause_types = sorted({c for c in rows if c})
            ai_suggestions = (contract.metadata_json or {}).get("ai_suggestions", {}).get("metadata")
            excerpt = ctx.text[:6000] if ctx and ctx.text else None
            summaries.append(
                {
                    "handle": handle.get("handle"),
                    "title": contract.title,
                    "contract_type": contract.contract_type,
                    "lifecycle_stage": contract.lifecycle_stage,
                    "risk_level": contract.risk_level,
                    "counterparty_name": contract.counterparty_name,
                    "jurisdiction": contract.jurisdiction,
                    "effective_date": contract.effective_date,
                    "expiration_date": contract.expiration_date,
                    "value_amount": contract.value_amount,
                    "currency": contract.currency,
                    "parties": [
                        {"name": p.name, "party_type": p.party_type} for p in parties
                    ],
                    "clause_types_present": clause_types,
                    "ai_metadata_suggestions": ai_suggestions,
                    "text_excerpt": excerpt,
                    "text_truncated": bool(
                        ctx and (ctx.text_was_truncated or (ctx.text and len(ctx.text) > 6000))
                    ),
                }
            )
        return summaries

    def _model_safe_result(
        self,
        db: Session,
        *,
        value: Any,
        org_id: str,
        session_id: str,
        user_id: str | None,
    ) -> Any:
        """Strip internal UUIDs from anything sent back into the Claude
        conversation; expose stable contract handles instead."""
        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for key, item in value.items():
                if key in INTERNAL_RESULT_KEYS:
                    continue
                if key == "contract_id" and isinstance(item, str) and item:
                    out["contract_handle"] = self._handle_for_contract(
                        db,
                        org_id=org_id,
                        session_id=session_id,
                        contract_id=item,
                        user_id=user_id,
                    )
                    continue
                out[key] = self._model_safe_result(
                    db, value=item, org_id=org_id, session_id=session_id, user_id=user_id
                )
            return out
        if isinstance(value, list):
            return [
                self._model_safe_result(
                    db, value=item, org_id=org_id, session_id=session_id, user_id=user_id
                )
                for item in value
            ]
        return value

    def _json_tool_result(self, value: Any) -> str:
        import json

        return json.dumps(value, default=str, sort_keys=True)

    async def run_structured_skill(
        self,
        db: Session,
        *,
        skill_name: str,
        org_id: str,
        created_by_user_id: str | None,
        input_payload: dict[str, Any],
        request_id: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        job_id: str | None = None,
        session_id: str | None = None,
        assistant_run_id: str | None = None,
        tool_call_id: str | None = None,
        commit: bool = True,
        contract_context: ContractAIContext | None = None,
        guardrails_handled: bool = False,
    ) -> BaseModel:
        """``guardrails_handled``: the caller has already checked the typed question and the answer (an assistant
        tool inside a chat turn that is guarded as a whole), so the gateway must not check them again.

        ``contract_context`` is for text that is not a stored contract (a drafting template
        being checked, ai.context.text_only_context): the skill reads that text instead of
        looking a contract up. Left out, the context comes from the payload's contract_id."""
        spec = skill_registry.get(skill_name)
        self._ensure_skill_enabled(db, org_id=org_id, spec=spec)

        model_config = {"temperature": spec.temperature, "max_tokens": spec.max_tokens}
        prompt_bundle = get_active_prompt_bundle(
            db,
            org_id=org_id,
            prompt_key=spec.prompt_key,
            default_version=spec.prompt_version,
            model_config=model_config,
        )
        # Whose walls and clearance apply to the contract text this skill reads. A
        # background job has no live actor: it was authorized when it was queued.
        actor = None if job_id else (db.get(User, created_by_user_id) if created_by_user_id else None)
        if contract_context is None:
            contract_context = self._maybe_contract_context(
                db,
                user=actor,
                org_id=org_id,
                input_payload=input_payload,
                resource_type=resource_type,
                resource_id=resource_id,
                skill_name=spec.name,
            )
        built_prompt = prompt_builder.build_structured_skill_prompt(
            spec=spec,
            prompt_bundle=prompt_bundle,
            input_payload=input_payload,
            contract_context=contract_context,
        )
        skill_run = AISkillRun(
            org_id=org_id,
            skill_name=spec.name,
            skill_version=spec.version,
            execution_mode=spec.execution_mode,
            status=AISkillRunStatus.RUNNING,
            resource_type=resource_type,
            resource_id=resource_id,
            contract_id=contract_context.contract.id if contract_context else input_payload.get("contract_id"),
            contract_version_id=contract_context.version.id if contract_context and contract_context.version else input_payload.get("contract_version_id"),
            text_snapshot_id=contract_context.snapshot.id if contract_context and contract_context.snapshot else input_payload.get("text_snapshot_id"),
            job_id=job_id,
            session_id=session_id,
            assistant_run_id=assistant_run_id,
            tool_call_id=tool_call_id,
            prompt_key=prompt_bundle.prompt_key,
            prompt_version=prompt_bundle.version,
            prompt_hash=prompt_bundle.prompt_hash,
            model=prompt_bundle.model_name,
            model_config_hash=prompt_bundle.model_config_hash,
            input_payload=_redacted_input(input_payload),
            started_at=utcnow(),
            created_by_user_id=created_by_user_id,
            updated_by_user_id=created_by_user_id,
        )
        db.add(skill_run)
        db.flush()
        write_timeline_event(
            db,
            org_id=org_id,
            resource_type=resource_type or "ai_skill",
            resource_id=resource_id or skill_run.id,
            event_type="ai.skill_started",
            title=f"AI skill started: {spec.name}",
            actor_user_id=created_by_user_id,
            request_id=request_id,
            job_id=job_id,
            skill_run_id=skill_run.id,
            details={"skill_run_id": skill_run.id, "skill_name": spec.name},
        )

        # Commit BEFORE waiting on Claude when this call owns the commit: a
        # caller's earlier audit write holds the app-wide audit-chain lock
        # until commit, and the AI call can take minutes — every other writer
        # would queue behind it. Both outcomes below commit anyway, so this
        # only makes the lock go sooner. commit=False callers keep their
        # atomicity and hold it (bounded by the DB's idle-transaction timeout).
        if commit:
            db.commit()
        ai_call_log: AICallLog | None = None
        try:
            # Feature = this skill, through the AI gateway: same prompt (built
            # above), budget and schema; the gateway checks the output against
            # spec.output_model (a cut-off answer or a missing/invalid tool call
            # raises into the failure handling below) and records the call. The ledger
            # row goes on THIS session (record_on=db): the citations below point
            # at it by foreign key, and it commits or rolls back with the run.
            result = await gateway_for(self.claude_client).structured(
                db,
                spec.name,
                ctx=AICallContext(
                    org_id=org_id,
                    user_id=created_by_user_id,
                    resource=(resource_type, resource_id) if (resource_type or resource_id) else None,
                    request_id=request_id,
                    job_id=job_id,
                    session_id=session_id,
                    assistant_run_id=assistant_run_id,
                    tool_call_id=tool_call_id,
                    skill_run_id=skill_run.id,
                    guardrails_handled=guardrails_handled or tool_call_id is not None,
                ),
                user_prompt=built_prompt.user_prompt,
                log_input=skill_run.input_payload,  # already redacted
                prompt=prompt_bundle,
                record_on=db,
                # Guardrails at the LLM level: the gateway checks the typed question before the call and the
                # skill's reply after it (skills that are a tool of the assistant or a job are exempt there).
                user_text_message=str(input_payload.get(spec.user_text_key) or "") if spec.user_text_key else None,
            )
            validated = result.data
            validation_status = self._validate_and_store_citations(
                db,
                org_id=org_id,
                skill_run=skill_run,
                resource_type=resource_type,
                resource_id=resource_id,
                contract_context=contract_context,
                output=validated,
                created_by_user_id=created_by_user_id,
            )
            skill_run.validation_status = validation_status
            skill_run.status = (
                AISkillRunStatus.NEEDS_REVIEW
                if validation_status == AIValidationStatus.NEEDS_REVIEW
                else AISkillRunStatus.SUCCEEDED
            )
            skill_run.output_payload = validated.model_dump(mode="json")
            skill_run.finished_at = utcnow()
            ai_call_log = db.get(AICallLog, result.call_id)
            # The gateway judged the schema; the citation check is this run's
            # final verdict, as the ledger row recorded before the gateway.
            ai_call_log.validation_status = validation_status
            ai_call_log.redaction_status = "redacted"
            self._persist_skill_output(
                db,
                spec=spec,
                output=validated,
                contract_context=contract_context,
                created_by_user_id=created_by_user_id,
                request_id=request_id,
                skill_run=skill_run,
                ai_call_log=ai_call_log,
            )
            self._record_usage(
                db,
                org_id=org_id,
                created_by_user_id=created_by_user_id,
                resource_type=resource_type,
                resource_id=resource_id,
                token_usage=result.usage,
                skill_run=skill_run,
            )
            write_timeline_event(
                db,
                org_id=org_id,
                resource_type=resource_type or "ai_skill",
                resource_id=resource_id or skill_run.id,
                event_type="ai.skill_succeeded",
                title=f"AI skill completed: {spec.name}",
                actor_user_id=created_by_user_id,
                request_id=request_id,
                job_id=job_id,
                skill_run_id=skill_run.id,
                ai_call_id=ai_call_log.id,
                details={"skill_run_id": skill_run.id, "validation_status": validation_status},
            )
            if job_id:
                self._finish_job(db, job_id=job_id, status="succeeded", error_message=None)
            if commit:
                db.commit()
            return validated
        except HTTPException as exc:
            # A cost-cap rejection (HTTP 429) raised before the Claude call must
            # propagate as-is, so the caller sees the real status and the daily
            # token cap holds. Mark the run failed, say why, and re-raise.
            skill_run.status = AISkillRunStatus.FAILED
            skill_run.validation_status = AIValidationStatus.INVALID
            skill_run.error_message = failure_from_exception(exc)["reason"]
            skill_run.finished_at = utcnow()
            if commit:
                db.commit()
            raise
        except Exception as exc:
            # A failed database statement leaves the session unusable until it is rolled back; without this the
            # FAILED marks below raised PendingRollbackError and the run stayed "running" for ever. Only for a
            # database error: a provider error leaves the session fine, and rolling back would also discard
            # this failed call's ledger row. Only when this call owns the commit: a commit=False caller keeps
            # its own transaction. (`db.is_active` is not the test: a statement the server refused leaves it True.)
            if commit and isinstance(exc, SQLAlchemyError):
                db.rollback()
            # No guessed answer is saved in place of a failed one: a regex reading of "the first date in the
            # text" passed as a successful job and could dispute a correct start date from the request form.
            failure = failure_from_exception(exc)
            skill_run.status = AISkillRunStatus.FAILED
            skill_run.validation_status = AIValidationStatus.INVALID
            skill_run.error_message = failure["reason"]  # plain; the raw text can carry the contract's own words
            skill_run.finished_at = utcnow()
            if job_id:
                self._finish_job(db, job_id=job_id, status="failed", error_message=failure["reason"], failure=failure)
            write_timeline_event(
                db,
                org_id=org_id,
                resource_type=resource_type or "ai_skill",
                resource_id=resource_id or skill_run.id,
                event_type="ai.skill_failed",
                title=f"AI skill failed: {spec.name}",
                actor_user_id=created_by_user_id,
                request_id=request_id,
                job_id=job_id,
                skill_run_id=skill_run.id,
                details={"skill_run_id": skill_run.id, "outcome": failure["outcome"], "reason": failure["reason"]},
            )
            if commit:
                db.commit()
            raise

    def _ensure_skill_enabled(self, db: Session, *, org_id: str, spec: SkillSpec) -> None:
        if spec.feature_flag is None:
            return
        setting = db.scalar(
            select(AdminSetting).where(AdminSetting.org_id == org_id, AdminSetting.key == spec.feature_flag)
        )
        # F-04: bool(setting.value) is fail-open for string flags (bool("false") is True);
        # use the shared coercion so a disabled skill actually stays disabled.
        enabled = (
            spec.enabled_by_default
            if setting is None
            else flag_value_is_enabled(setting.value, default=spec.enabled_by_default)
        )
        if not enabled:
            raise SetupError(f"The AI skill \"{spec.name}\" is switched off in settings.")

    def _maybe_contract_context(
        self,
        db: Session,
        *,
        user: User | None,
        org_id: str,
        input_payload: dict[str, Any],
        resource_type: str | None,
        resource_id: str | None,
        skill_name: str | None = None,
    ) -> ContractAIContext | None:
        contract_id = input_payload.get("contract_id")
        if resource_type == "contract" and resource_id:
            contract_id = resource_id
        if not contract_id:
            return None
        return build_contract_context(
            db,
            user=user,
            org_id=org_id,
            contract_id=contract_id,
            contract_version_id=input_payload.get("contract_version_id"),
            text_snapshot_id=input_payload.get("text_snapshot_id"),
            # Opt-in clause-scoped retrieval: a skill that sets focus_query (the
            # redline path passes the instruction) gets only the relevant clauses
            # instead of the whole truncated document.
            focus_query=input_payload.get("focus_query"),
            # playbook_review must not see the band its own findings produce.
            skill_name=skill_name,
        )

    def _validate_and_store_citations(
        self,
        db: Session,
        *,
        org_id: str,
        skill_run: AISkillRun,
        resource_type: str | None,
        resource_id: str | None,
        contract_context: ContractAIContext | None,
        output: BaseModel,
        created_by_user_id: str | None,
    ) -> str:
        citations = _collect_citations(output)
        if not citations:
            return AIValidationStatus.VALID
        source_text = contract_context.text if contract_context else ""
        is_ocr = bool(contract_context and contract_context.snapshot and contract_context.snapshot.ocr_provider)
        results = validate_citations(citations, source_text, is_ocr=is_ocr)
        status = AIValidationStatus.VALID
        for result in results:
            if result.validation_status != "valid":
                status = AIValidationStatus.NEEDS_REVIEW
            db.add(
                AICitation(
                    org_id=org_id,
                    skill_run_id=skill_run.id,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    contract_id=contract_context.contract.id if contract_context else None,
                    contract_version_id=contract_context.version.id if contract_context and contract_context.version else None,
                    text_snapshot_id=contract_context.snapshot.id if contract_context and contract_context.snapshot else None,
                    label=result.citation.label,
                    quote=result.citation.quote,
                    normalized_quote=result.normalized_quote,
                    page_number=result.citation.page_number,
                    start_char=result.citation.start_char,
                    end_char=result.citation.end_char,
                    validation_status=result.validation_status,
                    similarity_score=result.similarity_score,
                    metadata_json={"message": result.message},
                    created_by_user_id=created_by_user_id,
                    updated_by_user_id=created_by_user_id,
                )
            )
        return status

    def _persist_skill_output(
        self,
        db: Session,
        *,
        spec: SkillSpec,
        output: BaseModel,
        contract_context: ContractAIContext | None,
        created_by_user_id: str | None,
        request_id: str | None,
        skill_run: AISkillRun,
        ai_call_log: AICallLog | None,
    ) -> None:
        if contract_context is None:
            return
        if spec.name == "contract_metadata_extraction":
            self._persist_metadata(db, output=output, context=contract_context, created_by_user_id=created_by_user_id, request_id=request_id, skill_run=skill_run)
        elif spec.name == "clause_extraction":
            self._persist_clauses(db, output=output, context=contract_context, created_by_user_id=created_by_user_id)
        elif spec.name == "clause_labeling":
            self._persist_clause_labels(db, output=output, context=contract_context, created_by_user_id=created_by_user_id)
        # NOTE: contract_edit_suggestions is intentionally NOT auto-persisted
        # here. The edit_contract tool (its only caller) persists anchored,
        # version-linked ContractEdit rows itself. Auto-persisting here created
        # duplicate, un-acceptable edits (no assistant_edit_version → "Edit has
        # no assistant version to apply").
        elif spec.name == "obligation_extraction":
            self._persist_obligations(db, output=output, context=contract_context, created_by_user_id=created_by_user_id, request_id=request_id, skill_run=skill_run)
        elif spec.name == "renewal_extraction":
            self._persist_renewal(db, output=output, context=contract_context, created_by_user_id=created_by_user_id, request_id=request_id, skill_run=skill_run)

    def _persist_metadata(
        self,
        db: Session,
        *,
        output: BaseModel,
        context: ContractAIContext,
        created_by_user_id: str | None,
        request_id: str | None,
        skill_run: AISkillRun,
    ) -> None:
        metadata = output if isinstance(output, ContractMetadataOutput) else ContractMetadataOutput.model_validate(output)
        contract = context.contract
        # The row was loaded before a slow model call. Re-read it under a lock, or
        # a flag or value written meanwhile (auto_review_pending, a person's edit)
        # is silently overwritten by the stale metadata_json copied below.
        if db is not None:
            db.refresh(contract, with_for_update=True)
        before = {
            "title": contract.title,
            "contract_type": contract.contract_type,
            "counterparty_name": contract.counterparty_name,
            "jurisdiction": contract.jurisdiction,
            "risk_level": contract.risk_level,
            "value_amount": contract.value_amount,
            "currency": contract.currency,
            "effective_date": contract.effective_date,
            "expiration_date": contract.expiration_date,
        }
        suggestions = metadata.model_dump(mode="json", exclude_none=True)
        # Read before the copy below: it is shallow, so setdefault() writes into
        # the very ai_suggestions dict this would otherwise read back.
        previous_text = dict(((contract.metadata_json or {}).get("ai_suggestions") or {}).get("metadata") or {})
        existing_metadata = dict(contract.metadata_json or {})
        existing_metadata.setdefault("ai_suggestions", {})["metadata"] = suggestions
        existing_metadata["latest_metadata_skill_run_id"] = skill_run.id
        # AI values are suggestions (kept above). One is written onto the contract
        # only to fill a blank, or to refresh a value the AI itself wrote earlier,
        # never over a value a person entered. risk_level belongs to the weighted
        # risk score (contracts/risk.py), not to this extractor.
        applied: list[str] = []
        if metadata.confidence == "high" and metadata.citations:
            sources = dict(existing_metadata.get("field_sources") or {})
            for field in AI_FILLABLE_CONTRACT_FIELDS:
                value = getattr(metadata, field)
                if value is None:
                    continue
                if field == "counterparty_name" and db is not None:
                    from app.parties.service import our_entity_named

                    # Our own company is never the counterparty; the suggestion stays visible above.
                    if our_entity_named(db, contract.org_id, value):
                        continue
                if getattr(contract, field) in (None, "") or sources.get(field) == "ai":
                    setattr(contract, field, value)
                    sources[field] = "ai"
                    applied.append(field)
            existing_metadata["field_sources"] = sources
        contract.metadata_json = existing_metadata
        contract.updated_by_user_id = created_by_user_id
        # A new anchor date, or a new text reading that may now disagree with the
        # form's, changes every deadline counted from it.
        if any(
            before[f] != getattr(contract, f) or previous_text.get(f) != suggestions.get(f)
            for f in ("effective_date", "expiration_date")
        ):
            from app.core.deadlines import recompute_contract_deadlines

            recompute_contract_deadlines(db, contract)
        write_audit_log(
            db,
            action="contract.ai_metadata_extracted",
            resource_type="contract",
            resource_id=contract.id,
            org_id=contract.org_id,
            actor_user_id=created_by_user_id,
            request_id=request_id,
            before=before,
            after=suggestions,
            metadata={"skill_run_id": skill_run.id},
        )
        write_timeline_event(
            db,
            org_id=contract.org_id,
            resource_type="contract",
            resource_id=contract.id,
            event_type="contract.ai_metadata_extracted",
            title="AI metadata extracted",
            actor_user_id=created_by_user_id,
            request_id=request_id,
            skill_run_id=skill_run.id,
            details={
                "confidence": metadata.confidence,
                "applied_fields": applied,
                "fields": sorted(suggestions.keys()),
            },
        )

    def _persist_clauses(
        self,
        db: Session,
        *,
        output: BaseModel,
        context: ContractAIContext,
        created_by_user_id: str | None,
    ) -> None:
        clauses = output if isinstance(output, ClauseExtractionOutput) else ClauseExtractionOutput.model_validate(output)
        if context.snapshot is None:
            return
        rows = []
        for clause in clauses.clauses:
            # Never store the model's own start_char/end_char: it reads the text
            # but cannot count it, and the error compounds with depth (measured
            # on this corpus: 57% of stored offsets pointed at the wrong span,
            # median 68 chars off and growing to 188 past 6k). Locate the text it
            # returned instead — exact, or None so a citation that cannot be
            # resolved shows as unlocated rather than quoting the wrong clause.
            span = locate_phrase(context.snapshot.text, clause.text)
            start_char, end_char = span if span else (None, None)
            rows.append({"clause_type": clause.clause_type, "heading": clause.heading, "text": clause.text,
                         "start_char": start_char, "end_char": end_char, "confidence": clause.confidence})
        self._replace_clauses(db, rows=rows, context=context, created_by_user_id=created_by_user_id)

    def _persist_clause_labels(
        self,
        db: Session,
        *,
        output: BaseModel,
        context: ContractAIContext,
        created_by_user_id: str | None,
    ) -> None:
        """Labels name the Documents reader's segments; each stored clause takes
        that segment's own text and exact offsets (ai/clause_segments.py). The
        segments are rebuilt from the same pinned snapshot the prompt was built
        from, so a label's id means the same span here as it did there."""
        from app.ai.clause_segments import clause_rows, segments_from_elements
        from app.contract_files.models import ContractDocumentElement

        labels = output if isinstance(output, ClauseLabelingOutput) else ClauseLabelingOutput.model_validate(output)
        if context.snapshot is None:
            return
        elements = db.scalars(
            select(ContractDocumentElement)
            .where(ContractDocumentElement.text_snapshot_id == context.snapshot.id)
            .order_by(ContractDocumentElement.seq)
        ).all()
        segments = segments_from_elements(list(elements), context.snapshot.text or "")
        rows = clause_rows(segments, labels.labels, context.snapshot.text or "")
        self._replace_clauses(db, rows=rows, context=context, created_by_user_id=created_by_user_id)

    def _replace_clauses(
        self,
        db: Session,
        *,
        rows: list[dict],
        context: ContractAIContext,
        created_by_user_id: str | None,
    ) -> None:
        if context.version is None or context.snapshot is None:
            return
        # Lock the contract so two extractions can't replace the index at once, and
        # let only its current version replace it: an older version's extraction
        # finishing last must not bring its clauses back.
        current_version_id = db.scalar(
            select(Contract.current_authoritative_version_id)
            .where(Contract.id == context.contract.id)
            .with_for_update()
        )
        if current_version_id != context.version.id:
            return
        existing = db.scalars(
            select(ClauseExtraction).where(
                ClauseExtraction.org_id == context.contract.org_id,
                ClauseExtraction.contract_id == context.contract.id,
                ClauseExtraction.is_stale.is_(False),
            )
        ).all()
        if not rows:
            if existing:
                # Validate the replacement before the destructive swap: an empty
                # extraction must not wipe the clauses search, risk and the graph use.
                raise ValueError(
                    f"Clause extraction returned no clauses; kept the {len(existing)} existing clause(s)."
                )
            return
        for clause in existing:
            clause.is_stale = True
            clause.updated_by_user_id = created_by_user_id
        from app.contract_brain.clause_taxonomy import canonical_clause_type

        for row in rows:
            db.add(
                ClauseExtraction(
                    org_id=context.contract.org_id,
                    contract_id=context.contract.id,
                    contract_version_id=context.version.id,
                    text_snapshot_id=context.snapshot.id,
                    clause_type=canonical_clause_type(row["clause_type"]),
                    heading=row["heading"],
                    text=row["text"],
                    start_char=row["start_char"],
                    end_char=row["end_char"],
                    confidence=row["confidence"],
                    created_by_user_id=created_by_user_id,
                    updated_by_user_id=created_by_user_id,
                )
            )

    def _record_usage(
        self,
        db: Session,
        *,
        org_id: str,
        created_by_user_id: str | None,
        resource_type: str | None,
        resource_id: str | None,
        token_usage: dict[str, int | None],
        skill_run: AISkillRun,
    ) -> None:
        for metric, quantity in [
            ("ai.call", 1),
            ("ai.prompt_tokens", token_usage.get("prompt_tokens") or 0),
            ("ai.completion_tokens", token_usage.get("completion_tokens") or 0),
            ("ai.total_tokens", token_usage.get("total_tokens") or 0),
        ]:
            db.add(
                UsageRecord(
                    org_id=org_id,
                    user_id=created_by_user_id,
                    resource_type=resource_type or "ai_skill",
                    resource_id=resource_id or skill_run.id,
                    metric=metric,
                    quantity=float(quantity),
                    metadata_json={"skill_run_id": skill_run.id, "skill_name": skill_run.skill_name},
                    created_by_user_id=created_by_user_id,
                    updated_by_user_id=created_by_user_id,
                )
            )

    def _finish_job(
        self, db: Session, *, job_id: str, status: str, error_message: str | None, failure: dict | None = None
    ) -> None:
        job = db.get(JobRun, job_id)
        if job is None:
            return
        job.status = status
        job.progress = 100 if status == "succeeded" else job.progress
        job.finished_at = utcnow()
        job.error_message = error_message
        # A failed job carries why (app/ai/outcomes.py); a succeeded one never keeps an old failure.
        meta = {k: v for k, v in (job.metadata_json or {}).items() if k != "failure"}
        job.metadata_json = {**meta, "failure": failure} if failure else meta

    def _persist_obligations(
        self,
        db: Session,
        *,
        output: BaseModel,
        context: ContractAIContext,
        created_by_user_id: str | None,
        request_id: str | None,
        skill_run: AISkillRun,
    ) -> None:
        # The AI copies the wording; the obligations domain computes every date
        # from the contract's anchors (core/deadlines.py).
        from app.obligations.service import apply_extracted_obligations

        apply_extracted_obligations(
            db, contract=context.contract, version=context.version, output=output,
            skill_run=skill_run, created_by_user_id=created_by_user_id, request_id=request_id,
        )

    def _persist_renewal(
        self,
        db: Session,
        *,
        output: BaseModel,
        context: ContractAIContext,
        created_by_user_id: str | None,
        request_id: str | None,
        skill_run: AISkillRun,
    ) -> None:
        from app.renewals.service import apply_extracted_renewal

        apply_extracted_renewal(
            db, contract=context.contract, version=context.version, output=output,
            skill_run=skill_run, created_by_user_id=created_by_user_id, request_id=request_id,
        )


def _collect_citations(output: BaseModel) -> list[CitationInput]:
    citations: list[CitationInput] = []
    root_citations = getattr(output, "citations", None)
    if root_citations:
        citations.extend(root_citations)
    for item_name in ["clauses", "edits", "deviations", "obligations", "answers"]:
        for item in getattr(output, item_name, []) or []:
            citations.extend(getattr(item, "citations", []) or [])
    return citations


# Per-session-type context for the assistant turn. Static text only (never user
# input), keyed by AssistantSession.session_type.
_SESSION_CONTEXT: dict[str, str] = {
    AssistantSessionType.LEGAL_QUESTION: (
        "Session context: the user opened this chat from Legal Intake's \"General legal question\" "
        "form — they came to ask Legal a question. Their first message is the question followed by "
        "the jurisdiction, urgency and any related contract they gave. \"Jurisdiction: Not specified\" "
        "means they left it blank: then answer under Indian law, and open your answer by saying you "
        "assumed India and they should tell you if another jurisdiction applies. Follow "
        "<general_legal_questions>: answer first, state the jurisdiction and "
        "assumptions you relied on, then judge whether a lawyer is needed and, if so, offer in one "
        "sentence to send it to the legal team. File with create_intake_request only after they say "
        "yes, with type_label exactly \"Legal Question — General\" and a priority matching the "
        "urgency they gave (No rush=Low, Within a week=Medium, Within 48 hours=High, Today=Critical)."
    ),
}




# Shared with the session API (restoring a confirmation card after a reload).
_confirmation_details = confirmation_details


def _card_details(tool_result: dict[str, Any], tool_input: Any) -> dict[str, str]:
    """What a confirmation card shows. A tool that can say what it will do in words
    (a stage move: which contract, from where to where) hands that back with its
    confirmation; otherwise the card shows the action's own arguments."""
    card = tool_result.get("details")
    return card if isinstance(card, dict) and card else _confirmation_details(tool_input)

def _handle_for_contract_id(contract_id: str | None, handles: list[dict[str, Any]]) -> str | None:
    if not contract_id:
        return None
    for handle in handles:
        metadata = handle.get("metadata") or {}
        if handle.get("contract_id") == contract_id or metadata.get("contract_id") == contract_id:
            return handle.get("handle")
    return None


def _redacted_input(payload: dict[str, Any]) -> dict[str, Any]:
    # Scrub inline PII (emails, 16+ digit numbers) and oversized/sensitive text
    # recursively before this payload is persisted on the skill run + AI call log.
    return redact_ai_payload(payload)


ai_controller = AIController()
