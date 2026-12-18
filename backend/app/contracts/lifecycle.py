import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.contract_files.models import ContractEdit, ContractVersion
from app.contracts.models import Contract, ContractStageHistory
from app.core.audit import write_audit_log, write_timeline_event
from app.core.enums import ApprovalStatus, ContractLifecycleStage, ContractVersionSource

logger = logging.getLogger(__name__)

# Mirrors service.py's _PRE_APPROVAL_STAGES: the stages before the document is
# considered final. Duplicated locally (not imported) to avoid a cross-module
# coupling for three enum values.
_PRE_APPROVAL_STAGES = {
    ContractLifecycleStage.INTAKE,
    ContractLifecycleStage.DRAFTING,
    ContractLifecycleStage.REVIEW,
}

_DISPATCH_DELAY_SECONDS = 4
# Entering these stages means approvals were requested or decided, or signing
# finished; leaving them back to Review means a rejection or pull-back.
_GRAPH_REFRESH_STAGES = {
    ContractLifecycleStage.APPROVAL,
    ContractLifecycleStage.SIGNATURE,
    ContractLifecycleStage.ACTIVE,
}

# Lean 7-stage flow. Most forward hops are auto-advanced by events (approval
# completing → SIGNATURE, signing completing → ACTIVE), so users rarely drive
# these by hand. Backward hops (e.g. APPROVAL/SIGNATURE → REVIEW) cover
# rejections and rework. CLOSED is terminal (use the `archived` flag to retire).
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    ContractLifecycleStage.INTAKE: {
        ContractLifecycleStage.DRAFTING,
        ContractLifecycleStage.REVIEW,
    },
    ContractLifecycleStage.DRAFTING: {
        ContractLifecycleStage.REVIEW,
    },
    ContractLifecycleStage.REVIEW: {
        ContractLifecycleStage.DRAFTING,
        ContractLifecycleStage.APPROVAL,
        # Allow simple contracts to skip approval and go straight to signing.
        ContractLifecycleStage.SIGNATURE,
    },
    ContractLifecycleStage.APPROVAL: {
        ContractLifecycleStage.SIGNATURE,   # approval chain completed
        ContractLifecycleStage.REVIEW,      # rejected → back to review
    },
    ContractLifecycleStage.SIGNATURE: {
        ContractLifecycleStage.ACTIVE,      # signing completed
        ContractLifecycleStage.REVIEW,      # pulled back for changes
    },
    ContractLifecycleStage.ACTIVE: {
        ContractLifecycleStage.CLOSED,
    },
    ContractLifecycleStage.CLOSED: set(),
}


# The reason a permitted user gave for sending a contract past Review with open
# redlines, held while a workflow step is completed on their behalf. The workflow
# engine makes that move, so the override can't be passed to the transition as an
# argument; the route that completes the step sets it for the length of the call.
_redline_override_reason: ContextVar[str | None] = ContextVar("redline_override_reason", default=None)


@contextmanager
def redline_override(reason: str | None) -> Iterator[None]:
    """Within the block, leaving Review with open redlines is allowed and recorded
    with this reason on the stage history. Only the redline gate is affected. The
    caller must already have checked that the user holds contract:lifecycle_override
    and gave a reason: this does not."""
    token = _redline_override_reason.set(reason.strip() if reason and reason.strip() else None)
    try:
        yield
    finally:
        _redline_override_reason.reset(token)


def parse_stage_slas(raw: str) -> dict[str, int]:
    """Parse the "stage:days,stage:days" SLA setting; malformed entries are
    skipped so a bad env value degrades to fewer SLAs, never a crash."""
    out: dict[str, int] = {}
    for part in (raw or "").split(","):
        if ":" not in part:
            continue
        stage, _, days = part.strip().partition(":")
        try:
            out[stage.strip()] = int(days)
        except ValueError:
            continue
    return out


def current_approval_chain(db: Session, contract: Contract, version_id: str | None = None) -> list:
    """The approval rows of a version's LATEST submission (the contract's current version by default).

    A rejected submission is never cancelled, so it stays behind as history; anything that
    asks where approval stands (the gate, the request page's chain) must look at the latest
    submission only, or an old rejected row would speak for an approval that has since
    succeeded. Empty when the version has not been submitted."""
    from app.approvals.models import ApprovalRequest
    from app.approvals.submissions import latest_submission

    rows = db.scalars(
        select(ApprovalRequest).where(
            ApprovalRequest.contract_id == contract.id,
            ApprovalRequest.contract_version_id == (version_id or contract.current_authoritative_version_id),
            ApprovalRequest.status != ApprovalStatus.CANCELLED,
        )
    ).all()
    return latest_submission(rows)


def version_approval_state(db: Session, contract: Contract, version_id: str | None = None) -> str:
    """Where approval stands for ONE version of the contract.

    Approval belongs to a version: an edit makes a new version that nobody has approved. States:

    * ``"none"``     — the contract never went through approval (a workflow with no Approval step, or an override),
                       so there is no approval to be out of date;
    * ``"approved"`` — the version's latest submission is approved on every rung;
    * ``"pending"``  — it is with the approvers;
    * ``"rejected"`` — a rung rejected it;
    * ``"changed"``  — the contract has been through approval but this version never was:
                       it was edited (or replaced) afterwards.
    """
    from app.approvals.models import ApprovalRequest

    ever_submitted = db.scalar(
        select(ApprovalRequest.id).where(
            ApprovalRequest.contract_id == contract.id,
            ApprovalRequest.status != ApprovalStatus.CANCELLED,
        ).limit(1)
    )
    if ever_submitted is None:
        return "none"
    chain = current_approval_chain(db, contract, version_id)
    if not chain:
        return "changed"
    if any(row.status == ApprovalStatus.REJECTED for row in chain):
        return "rejected"
    if all(row.status == ApprovalStatus.APPROVED for row in chain):
        return "approved"
    return "pending"


def _current_version_approved(db: Session, contract: Contract) -> bool:
    """True when the current version's LATEST approval submission has every live rung approved.

    Counting an old rejected submission would veto an approval that has since succeeded
    (reject, resubmit the same version, approve) and strand the contract in Approval."""
    current = current_approval_chain(db, contract)
    return bool(current) and all(row.status == ApprovalStatus.APPROVED for row in current)


def open_redline_count(db: Session, contract_id: str) -> int:
    """Suggested changes on this contract that nobody has accepted or rejected yet.
    The one number the Review gate, the readiness check and the chat all go by."""
    return (
        db.scalar(
            select(func.count(ContractEdit.id)).where(
                ContractEdit.contract_id == contract_id,
                ContractEdit.status == "proposed",
            )
        )
        or 0
    )


def allowed_transitions_for(stage: str) -> list[str]:
    return sorted(ALLOWED_TRANSITIONS.get(stage, set()))


# job type -> (singular, plural, the page where its result is shown)
_ACTIVATION_JOBS = {
    "obligation_extraction": ("obligation", "obligations", "Obligations"),
    "renewal_extraction": ("renewal", "renewals", "Renewals"),
}


def activation_note(*, wanted: tuple[str, ...], scheduled: list[str], has_text: bool) -> str:
    """What happened to the extraction when a contract became Active, said as it was. "Being monitored" is
    only true when the rows are already on file: a contract with no readable text, or one whose job was
    already on record (running, done or failed), is not being monitored by anything just queued."""
    if not wanted:
        return "Obligations and renewals are already on file and being monitored."
    queued = [t for t in wanted if t in scheduled]
    left = [t for t in wanted if t not in scheduled]
    parts = []
    if queued:
        names = " and ".join(_ACTIVATION_JOBS[t][0] for t in queued).capitalize()
        parts.append(f"{names} extraction {'was' if len(queued) == 1 else 'were'} queued automatically.")
    if left:
        what = " and ".join(_ACTIVATION_JOBS[t][1] for t in left)
        parts.append(
            f"The contract has no readable text yet, so {what} were not extracted and are not being monitored."
            if not has_text
            else f"Extraction of {what} was not queued again: an earlier one is already on record "
            f"(check the {' and '.join(_ACTIVATION_JOBS[t][2] for t in left)} page{'s' if len(left) > 1 else ''})."
        )
    return " ".join(parts)


class ContractLifecycleService:
    """Lifecycle stage transitions and their stage-entry side effects.

    Part of the DI migration (see backend/DI_MIGRATION.md). Merges the former
    ``lifecycle.py`` (the state machine) and ``stage_triggers.py`` (best-effort
    work started on arriving in a stage) into one class, since the triggers
    were only ever called from inside a transition. Pure helpers that don't
    touch ``db`` (``allowed_transitions_for``, ``parse_stage_slas``,
    ``ALLOWED_TRANSITIONS``) stay module-level.
    """

    def __init__(self, db: Session):
        self.db = db

    def transition_contract_stage(
        self,
        *,
        contract: Contract,
        to_stage: str,
        actor_user_id: str,
        reason: str | None = None,
        override: bool = False,
        override_authorized: bool = False,
        signed_confirmation: bool = False,
        request_id: str | None = None,
    ) -> Contract:
        db = self.db
        # Row-lock the contract for the duration of this transition — the single
        # most-contended state machine in the app (11+ call sites: approvals,
        # signatures, flows, renewals). Without it, two concurrent transitions can
        # both read the same from_stage and one silently overwrites the other,
        # while both still commit audit/history rows that no longer match reality.
        contract = db.scalar(select(Contract).where(Contract.id == contract.id).with_for_update())
        from_stage = contract.lifecycle_stage
        allowed = ALLOWED_TRANSITIONS.get(from_stage, set())
        if to_stage not in allowed:
            if not override:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"Invalid lifecycle transition from {from_stage} to {to_stage}",
                )
            if not override_authorized:
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN,
                    "Your role can't override this rule. Ask an administrator, or follow the normal steps.",
                )
        authorized_override = override and override_authorized

        # "Approved before signature". The approval engine moves Approval → Signature
        # with an authorized override once the chain completes; every other caller
        # (workflow steps, the assistant, manual moves) is held to the chain here
        # instead of being able to walk around it.
        if (
            from_stage == ContractLifecycleStage.APPROVAL
            and to_stage == ContractLifecycleStage.SIGNATURE
            and not authorized_override
            and not _current_version_approved(db, contract)
        ):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "This contract can't move to Signature until the approval chain for its "
                "current version is approved.",
            )

        # The ONE real gate on leaving Review: every proposed redline must be
        # accepted or rejected first. The workspace already tells the user this
        # explicitly ("N open redlines — override needs a reason"); this makes
        # that copy true instead of decorative. Overriding needs both the
        # contract:lifecycle_override permission AND a stated reason — the
        # reason is what actually lands on the stage-history audit row.
        if from_stage in _PRE_APPROVAL_STAGES and to_stage not in _PRE_APPROVAL_STAGES:
            pending_redlines = open_redline_count(db, contract.id)
            if pending_redlines > 0:
                routed_reason = _redline_override_reason.get()
                if routed_reason and not authorized_override:
                    # Approved by the route that completed the workflow step.
                    override = override_authorized = authorized_override = True
                    reason = reason if reason and reason.strip() else routed_reason
                if not authorized_override:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        f"{pending_redlines} open redline(s) must be accepted or rejected before "
                        "the contract can leave Review. Someone with override rights can send it "
                        "on with a reason.",
                    )
                if not reason or not reason.strip():
                    raise HTTPException(
                        status.HTTP_422_UNPROCESSABLE_CONTENT,
                        "Overriding open redlines requires a reason.",
                    )

        if to_stage == ContractLifecycleStage.ACTIVE and signed_confirmation and not authorized_override:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Marking a contract active without a signed copy needs override rights.",
            )
        if to_stage == ContractLifecycleStage.ACTIVE and not authorized_override:
            has_signed_version = (
                db.scalar(
                    select(ContractVersion.id)
                    .where(
                        ContractVersion.contract_id == contract.id,
                        ContractVersion.source == ContractVersionSource.SIGNED,
                    )
                    .limit(1)
                )
                is not None
            )
            if not has_signed_version and not signed_confirmation:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "Activating a contract requires a signed version or an explicit signed confirmation",
                )
        contract.lifecycle_stage = to_stage
        contract.updated_by_user_id = actor_user_id
        db.add(
            ContractStageHistory(
                org_id=contract.org_id,
                contract_id=contract.id,
                from_stage=from_stage,
                to_stage=to_stage,
                reason=reason,
                changed_by_user_id=actor_user_id,
                changed_at=datetime.now(UTC),
                override_used=override,
                created_by_user_id=actor_user_id,
                updated_by_user_id=actor_user_id,
            )
        )
        write_audit_log(
            db,
            action="contract.lifecycle_changed",
            resource_type="contract",
            resource_id=contract.id,
            org_id=contract.org_id,
            actor_user_id=actor_user_id,
            request_id=request_id,
            before={"lifecycle_stage": from_stage},
            after={"lifecycle_stage": to_stage},
            metadata={
                "reason": reason,
                "override": override,
                "override_authorized": override_authorized,
                "signed_confirmation": signed_confirmation,
            },
        )
        write_timeline_event(
            db,
            org_id=contract.org_id,
            resource_type="contract",
            resource_id=contract.id,
            event_type="contract.lifecycle_changed",
            title=f"Stage changed to {to_stage}",
            actor_user_id=actor_user_id,
            request_id=request_id,
            details={"from_stage": from_stage, "to_stage": to_stage, "reason": reason},
        )

        # Arriving in a stage starts the work: queue analysis on Review, prompt
        # signature on Signature, extract obligations/renewals on Active.
        # Best-effort — a trigger failure never blocks the transition.
        self._fire_stage_entry_triggers(
            contract=contract,
            from_stage=from_stage,
            to_stage=to_stage,
            actor_user_id=actor_user_id,
        )
        return contract

    # --- Stage-entry triggers (formerly stage_triggers.py) -------------------
    # Called for every successful transition, no matter who initiated it (user,
    # approval auto-advance, signature webhook, expiry sweep). Best-effort by
    # design — a trigger failure must never block or roll back a lifecycle
    # transition, so everything is wrapped and logged.
    #
    # Dispatch note: the caller owns the transaction (transition does not
    # commit), so Celery dispatch uses a short countdown to let the caller's
    # commit land before the worker reads the JobRun row. Idempotency keys
    # match the upload / signature paths, so a re-fired trigger reuses the
    # existing job instead of duplicating work.

    def _fire_stage_entry_triggers(
        self,
        *,
        contract: Contract,
        from_stage: str,
        to_stage: str,
        actor_user_id: str | None,
    ) -> None:
        db = self.db
        try:
            if to_stage == ContractLifecycleStage.REVIEW:
                self._on_enter_review(contract=contract, actor_user_id=actor_user_id)
            elif to_stage == ContractLifecycleStage.SIGNATURE:
                self._on_enter_signature(contract=contract, actor_user_id=actor_user_id)
            elif to_stage == ContractLifecycleStage.ACTIVE:
                self._on_enter_active(contract=contract, actor_user_id=actor_user_id)
            if to_stage in _GRAPH_REFRESH_STAGES or (
                to_stage == ContractLifecycleStage.REVIEW and from_stage in _GRAPH_REFRESH_STAGES
            ):
                self._schedule_graph_refresh(
                    contract=contract, actor_user_id=actor_user_id, to_stage=to_stage
                )
            # Auto-resume any workflow run waiting on this contract's stage.
            from app.workflows.service import advance_flow_for_contract
            advance_flow_for_contract(db, contract=contract, actor_user_id=actor_user_id)
        except Exception:
            logger.warning(
                "stage-entry trigger failed (%s -> %s, contract %s)",
                from_stage,
                to_stage,
                contract.id,
                exc_info=True,
            )

    def _authoritative_artifacts(self, contract: Contract):
        from app.contract_files.models import ContractTextSnapshot, ContractVersion

        version = (
            self.db.get(ContractVersion, contract.current_authoritative_version_id)
            if contract.current_authoritative_version_id
            else None
        )
        snapshot = (
            self.db.get(ContractTextSnapshot, version.text_snapshot_id)
            if version is not None and version.text_snapshot_id
            else None
        )
        return version, snapshot

    def _queue_and_schedule(
        self, *, contract: Contract, actor_user_id: str | None, job_types: tuple[str, ...]
    ) -> list[str]:
        """Create (idempotent) jobs and schedule their dispatch after the caller's
        commit. Returns the job types actually scheduled."""
        from app.jobs.models import JobRun  # noqa: F401  (model import for typing clarity)
        from app.jobs.service import create_job
        from app.jobs.tasks import run_ai_job

        db = self.db
        version, snapshot = self._authoritative_artifacts(contract)
        if version is None or snapshot is None:
            return []
        scheduled: list[str] = []
        for job_type in job_types:
            job = create_job(
                db,
                org_id=contract.org_id,
                job_type=job_type,
                resource_type="contract",
                resource_id=contract.id,
                created_by_user_id=actor_user_id,
                idempotency_key=f"{job_type}:{version.id}:{snapshot.id}",
                metadata={
                    "contract_version_id": version.id,
                    "text_snapshot_id": snapshot.id,
                },
            )
            db.flush()
            if job.status in {"succeeded", "running"} or job.celery_task_id:
                # Already done, in flight, or already dispatched by the upload path
                # (which also queues these jobs with the same idempotency key). The
                # celery_task_id guard prevents a second dispatch of the same job.
                continue
            job.celery_task_id = run_ai_job.apply_async(
                args=[job.id], countdown=_DISPATCH_DELAY_SECONDS
            ).id
            scheduled.append(job_type)
        return scheduled

    def _schedule_graph_refresh(
        self, *, contract: Contract, actor_user_id: str | None, to_stage: str
    ) -> None:
        """Rebuild the knowledge graph after approvals, rejections and signatures, not
        only after extraction jobs, so it never keeps asserting an outdated outcome."""
        from app.core.database import utcnow
        from app.jobs.service import create_job
        from app.jobs.tasks import run_ai_job

        version, snapshot = self._authoritative_artifacts(contract)
        if version is None:
            return
        job = create_job(
            self.db,
            org_id=contract.org_id,
            job_type="contract_brain_ingestion",
            resource_type="contract",
            resource_id=contract.id,
            created_by_user_id=actor_user_id,
            idempotency_key=(
                f"contract_brain_ingestion:{version.id}:stage:{to_stage}:{utcnow().timestamp()}"
            ),
            metadata={
                "contract_version_id": version.id,
                "text_snapshot_id": snapshot.id if snapshot else None,
                "trigger_reason": f"entered_{to_stage}",
            },
        )
        self.db.flush()
        job.celery_task_id = run_ai_job.apply_async(
            args=[job.id], countdown=_DISPATCH_DELAY_SECONDS
        ).id

    def _notify_owner(
        self,
        *,
        contract: Contract,
        actor_user_id: str | None,
        event_type: str,
        subject: str,
        body: str,
    ) -> None:
        """In-app notification to the contract owner — skipped when the owner did
        the action themselves (no self-noise)."""
        from app.notifications.models import Notification

        if not contract.owner_user_id or contract.owner_user_id == actor_user_id:
            return
        self.db.add(
            Notification(
                org_id=contract.org_id,
                user_id=contract.owner_user_id,
                channel="in_app",
                event_type=event_type,
                subject=subject,
                body=body,
                status="sent",
            )
        )

    def _on_enter_review(self, *, contract: Contract, actor_user_id: str | None) -> None:
        from app.contract_brain.models import ClauseExtraction

        already_analyzed = (
            self.db.scalar(
                select(ClauseExtraction.id)
                .where(
                    ClauseExtraction.contract_id == contract.id,
                    ClauseExtraction.is_stale.is_(False),
                )
                .limit(1)
            )
            is not None
        )
        scheduled: list[str] = []
        if not already_analyzed:
            scheduled = self._queue_and_schedule(
                contract=contract,
                actor_user_id=actor_user_id,
                job_types=("metadata_extraction", "clause_extraction", "embeddings"),
            )
        self._notify_owner(
            contract=contract,
            actor_user_id=actor_user_id,
            event_type="lifecycle.entered_review",
            subject=f"In review: {contract.title}",
            body=(
                f'"{contract.title}" entered Review. '
                + (
                    "AI analysis was queued automatically — findings will appear shortly."
                    if scheduled
                    else "AI analysis is ready — work the flagged issues and redlines."
                )
            ),
        )

    def _on_enter_signature(self, *, contract: Contract, actor_user_id: str | None) -> None:
        counterparty = contract.counterparty_name or "the counterparty"
        self._notify_owner(
            contract=contract,
            actor_user_id=actor_user_id,
            event_type="lifecycle.entered_signature",
            subject=f"Ready to sign: {contract.title}",
            body=f'"{contract.title}" cleared approval. Send it to {counterparty} for signature.',
        )

    def _on_enter_active(self, *, contract: Contract, actor_user_id: str | None) -> None:
        from app.obligations.models import Obligation
        from app.renewals.models import RenewalEvent

        job_types: list[str] = []
        has_obligations = (
            self.db.scalar(select(Obligation.id).where(Obligation.contract_id == contract.id).limit(1))
            is not None
        )
        if not has_obligations:
            job_types.append("obligation_extraction")
        has_renewal = (
            self.db.scalar(select(RenewalEvent.id).where(RenewalEvent.contract_id == contract.id).limit(1))
            is not None
        )
        if not has_renewal:
            job_types.append("renewal_extraction")
        scheduled = (
            self._queue_and_schedule(
                contract=contract, actor_user_id=actor_user_id, job_types=tuple(job_types)
            )
            if job_types
            else []
        )
        version, snapshot = self._authoritative_artifacts(contract)
        self._notify_owner(
            contract=contract,
            actor_user_id=actor_user_id,
            event_type="lifecycle.entered_active",
            subject=f"Now active: {contract.title}",
            body=f'"{contract.title}" is now active. '
            + activation_note(
                wanted=tuple(job_types), scheduled=scheduled, has_text=version is not None and snapshot is not None
            ),
        )


# DI-MIGRATION: temporary wrapper — remove once all callers use
# get_contract_lifecycle_service(). Tracked in backend/DI_MIGRATION.md
def transition_contract_stage(
    db: Session,
    *,
    contract: Contract,
    to_stage: str,
    actor_user_id: str,
    reason: str | None = None,
    override: bool = False,
    override_authorized: bool = False,
    signed_confirmation: bool = False,
    request_id: str | None = None,
) -> Contract:
    return ContractLifecycleService(db).transition_contract_stage(
        contract=contract,
        to_stage=to_stage,
        actor_user_id=actor_user_id,
        reason=reason,
        override=override,
        override_authorized=override_authorized,
        signed_confirmation=signed_confirmation,
        request_id=request_id,
    )
