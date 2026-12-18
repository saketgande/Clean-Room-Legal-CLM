import difflib
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.contract_brain.models import ClauseExtraction
from app.contract_files.models import (
    ContractEdit,
    ContractShare,
    ContractTextSnapshot,
    ContractVersion,
)
from app.contracts import contract_types as ct
from app.contracts.access import ContractAccessService, accessible_contract_filter
from app.contracts.blanks import find_blanks
from app.contracts.models import Contract, ContractParty, ContractStageHistory
from app.core.audit import write_audit_log, write_timeline_event
from app.core.enums import (
    ContractLifecycleStage,
    ContractVersionSource,
    PlaybookStatus,
    UserStatus,
)
from app.core.models import ResourceTimelineEvent
from app.playbooks.models import PlaybookRun, PlaybookVersion

# Pre-approval stages where a guided "what's next" review makes sense.
_PRE_APPROVAL_STAGES = {
    ContractLifecycleStage.INTAKE,
    ContractLifecycleStage.DRAFTING,
    ContractLifecycleStage.REVIEW,
}
_DIFF_MAX_LINES = 4000

# Proposal versions: previews that are never promoted (a manual redline proposal, a
# playbook redline, an assistant edit). The source alone can't say so — the version an
# accepted batch of edits becomes, and an internal party's negotiation upload, carry the
# same sources and DO become current. Only proposals pair the source with these methods.
# The text of a version built by accepting suggested changes (contract_files.routes).
ACCEPTED_TEXT = "accepted_redline_text"
_PROPOSAL_KINDS = {
    (ContractVersionSource.USER_REDLINE, "manual_edit_text"),
    (ContractVersionSource.PLAYBOOK_REDLINE, "playbook_redline_text"),
    (ContractVersionSource.ASSISTANT_EDIT, "assistant_edit_text"),
}


def same_text_version_ids(db: Session, contract: Contract, *, landed: set[str] | None = None) -> list[str]:
    """The current version plus the versions right before it whose review still covers the
    current text, newest first: byte-identical text (a signed copy, a no-op editor save, an
    unchanged counterparty return), or the version a person ACCEPTED suggested changes on
    (the accepted version is that review's own wording applied: re-reviewing it was paid for
    an answer the person already gave). Work done on any of them counts for the text now current.
    A person's own edit after that is new text: the walk stops there. ``landed``, when given,
    is filled with the ids that sit before an accepted version: their "fixed" findings are in the text.

    Consecutive only: the walk stops at the first version whose text differs, skipping
    proposals (never current, so not part of the text's history). A restore of older text
    must not inherit that text's old review: its issues may have been marked "fixed" in
    the versions between, and the fixed wording is gone again. Deleted versions still
    count as history, so deleting the fixed version can't bridge the gap either.
    """
    current_id = contract.current_authoritative_version_id
    if not current_id:
        return []
    current_text = (
        select(ContractTextSnapshot.text)
        .join(ContractVersion, ContractVersion.text_snapshot_id == ContractTextSnapshot.id)
        .where(ContractVersion.id == current_id)
        .scalar_subquery()
    )
    rows = db.execute(
        select(
            ContractVersion.id,
            ContractVersion.source,
            ContractTextSnapshot.extraction_method,
            # NULL (no snapshot on either side) is not "same": fail closed.
            (ContractTextSnapshot.text == current_text).label("same"),
            func.md5(ContractTextSnapshot.text).label("digest"),
        )
        .outerjoin(ContractTextSnapshot, ContractTextSnapshot.id == ContractVersion.text_snapshot_id)
        .where(ContractVersion.org_id == contract.org_id, ContractVersion.contract_id == contract.id)
        .order_by(ContractVersion.created_at.desc(), ContractVersion.version_number.desc())
    ).all()
    ids = [current_id]
    older = False
    newer = None  # the last version taken: an accepted one lets the walk past a text change
    for row in rows:
        if row.id == current_id:
            older, newer = True, row
            continue
        if not older or (row.source, row.extraction_method) in _PROPOSAL_KINDS:
            continue
        bridged = newer.extraction_method == ACCEPTED_TEXT and row.digest is not None
        same = row.same if newer.id == current_id else row.digest == newer.digest
        if not (same or bridged):
            break
        if landed is not None and (bridged or newer.id in landed):
            landed.add(row.id)
        ids.append(row.id)
        newer = row
    return ids


TYPE_NEEDED_CAP = 500


class ContractService:
    """Contract read/update operations.

    Part of the DI migration (see backend/DI_MIGRATION.md). Constructed with a
    ``db`` session; every method that used to take ``db`` as its first
    positional argument now reads ``self.db`` instead. ``access`` defaults to
    a ``ContractAccessService`` built from the same session but can be
    overridden (e.g. with a fake) in tests.
    """

    def __init__(self, db: Session, *, access: ContractAccessService | None = None):
        self.db = db
        self.access = access or ContractAccessService(db)

    def get_contract_for_user(self, *, contract_id: str, user: User, edit: bool = False) -> Contract:
        """The contract, or 404 when the user cannot open it. ``edit=True`` also needs the right to change
        what hangs off it (owner, creator, admin or an update-level grant): 403 for a reader."""
        db = self.db
        contract = db.get(Contract, contract_id)
        if (
            contract is None
            or contract.org_id != user.org_id
            or contract.deleted_at is not None
            or not self.access.user_can_access_contract(contract=contract, user=user)
        ):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Contract not found")
        if edit and not self.access.user_can_edit_contract(contract=contract, user=user):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You can read this contract but not change it")
        return contract

    def list_contracts_for_user(
        self,
        *,
        user: User,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Contract]:
        # Per-row access is enforced inside the SQL via accessible_contract_filter
        # (no Python post-filtering), so LIMIT/OFFSET page over already-authorized
        # rows. The ContractResponse serializer only reads scalar columns on
        # Contract — there is no relationship traversal here, so no eager-load is
        # needed to avoid N+1. Bounds are validated at the route layer; clamp here
        # too so direct service callers can't request an unbounded page.
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        return self.db.scalars(
            select(Contract)
            .where(
                Contract.org_id == user.org_id,
                Contract.deleted_at.is_(None),
                accessible_contract_filter(user),
            )
            .order_by(Contract.updated_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()

    def update_contract_metadata(
        self,
        *,
        contract: Contract,
        user: User,
        updates: dict,
        request_id: str | None = None,
    ) -> Contract:
        """Apply partial metadata updates to a contract.

        Semantics: ``None`` values in ``updates`` are skipped, not cleared. To
        clear a previously-set field, callers must pass a sentinel handled at
        the schema layer (e.g. an explicit empty string for string fields) —
        `null` over the wire is interpreted as "leave this field alone". This is
        intentional to match Pydantic's ``exclude_unset`` semantics used by the
        PATCH route. Callers needing true field clearing should add an explicit
        "clear_X" flag to the schema rather than relying on this function.
        """
        db = self.db
        before = {
            "title": contract.title,
            "contract_type": contract.contract_type,
            "counterparty_name": contract.counterparty_name,
            "jurisdiction": contract.jurisdiction,
            "confidentiality": contract.confidentiality,
            "risk_level": contract.risk_level,
            "value_amount": contract.value_amount,
            "currency": contract.currency,
            "effective_date": contract.effective_date,
            "expiration_date": contract.expiration_date,
            "metadata_json": contract.metadata_json,
        }
        for key, value in updates.items():
            if value is not None and hasattr(contract, key):
                setattr(contract, key, value)
        human_fields = [
            k for k, v in updates.items() if v is not None and k != "metadata_json" and hasattr(contract, k)
        ]
        if human_fields:
            # A person set these: record it so the AI metadata extractor never overwrites them.
            meta = dict(contract.metadata_json or {})
            meta["field_sources"] = {**(meta.get("field_sources") or {}), **{k: "user" for k in human_fields}}
            contract.metadata_json = meta
        contract.updated_by_user_id = user.id
        if {"effective_date", "expiration_date"} & set(human_fields):
            # Deadlines are counted from these dates; recount them in this transaction
            # so a date and the deadlines derived from it never disagree. Also when the
            # value is unchanged: a person setting it settles a form-vs-text conflict.
            from app.core.deadlines import recompute_contract_deadlines

            recompute_contract_deadlines(db, contract)
        write_audit_log(
            db,
            action="contract.metadata_updated",
            resource_type="contract",
            resource_id=contract.id,
            org_id=user.org_id,
            actor_user_id=user.id,
            request_id=request_id,
            before=before,
            after=updates,
        )
        write_timeline_event(
            db,
            org_id=contract.org_id,
            resource_type="contract",
            resource_id=contract.id,
            event_type="contract.metadata_updated",
            title="Contract metadata updated",
            actor_user_id=user.id,
            request_id=request_id,
            details={"updated_fields": sorted(updates.keys())},
        )
        db.commit()
        db.refresh(contract)
        return contract

    def set_contract_type(
        self, *, contract: Contract, user: User, contract_type: str, request_id: str | None = None
    ) -> Contract:
        """A person picks the type from the fixed list. Touches the type and who chose it,
        nothing else: no stage move, deadline recount, playbook re-pick or workflow call."""
        if contract_type not in ct.VALUES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Pick a contract type from the list")
        old = contract.contract_type
        meta = dict(contract.metadata_json or {})
        sources = dict(meta.get("field_sources") or {})
        if old == contract_type and sources.get("contract_type") == "user":
            return contract
        sources["contract_type"] = "user"  # _persist_metadata never overwrites a person's value
        meta["field_sources"] = sources
        contract.contract_type = contract_type
        contract.metadata_json = meta
        contract.updated_by_user_id = user.id
        label = ct.label_of(contract_type)
        if not (old or "").strip():
            title = f"Contract type set to {label} (was not set)"
        elif old != contract_type:
            title = f"Contract type changed from {old} to {label}"
        else:
            title = f"Contract type confirmed as {label}"
        write_audit_log(
            self.db,
            action="contract.type_changed",
            resource_type="contract",
            resource_id=contract.id,
            org_id=user.org_id,
            actor_user_id=user.id,
            request_id=request_id,
            before={"contract_type": old},
            after={"contract_type": contract_type},
        )
        write_timeline_event(
            self.db,
            org_id=contract.org_id,
            resource_type="contract",
            resource_id=contract.id,
            event_type="contract.type_changed",
            title=title,
            actor_user_id=user.id,
            request_id=request_id,
            details={"from": old, "to": contract_type},
        )
        self.db.commit()
        self.db.refresh(contract)
        return contract

    def list_type_needed(self, *, user: User) -> dict:
        """Contracts the viewer can open whose type is unknown or looks wrong (newest first)."""
        known = [v.lower() for v in ct.VALUES if v != "other"]
        rows = self.db.scalars(
            select(Contract)
            .where(
                Contract.org_id == user.org_id,
                Contract.deleted_at.is_(None),
                accessible_contract_filter(user),
                Contract.archived.is_(False),
                Contract.lifecycle_stage != "closed",
                or_(
                    Contract.contract_type.is_(None),
                    func.trim(Contract.contract_type) == "",
                    func.lower(Contract.contract_type).not_in(known),
                ),
            )
            .order_by(Contract.created_at.desc())
        ).all()
        needed = [
            c for c in rows
            if ct.type_needed(c.contract_type, c.title, c.metadata_json, c.lifecycle_stage, c.archived)
        ]
        return {
            "items": [
                {
                    "id": c.id, "title": c.title, "counterparty_name": c.counterparty_name,
                    "stage": c.lifecycle_stage, "contract_type": c.contract_type,
                    "suggested_type": ct.suggested_type(
                        c.contract_type, c.title, c.metadata_json, c.lifecycle_stage, c.archived
                    ),
                }
                for c in needed[:TYPE_NEEDED_CAP]
            ],
            "truncated": len(needed) > TYPE_NEEDED_CAP,
        }

    def list_contract_stage_history(self, *, contract: Contract) -> list[ContractStageHistory]:
        return self.db.scalars(
            select(ContractStageHistory)
            .where(ContractStageHistory.org_id == contract.org_id, ContractStageHistory.contract_id == contract.id)
            .order_by(ContractStageHistory.changed_at.asc())
        ).all()

    def list_contract_activity(self, *, contract: Contract, limit: int = 100) -> list[ResourceTimelineEvent]:
        return self.db.scalars(
            select(ResourceTimelineEvent)
            .where(
                ResourceTimelineEvent.org_id == contract.org_id,
                ResourceTimelineEvent.resource_type == "contract",
                ResourceTimelineEvent.resource_id == contract.id,
            )
            .order_by(ResourceTimelineEvent.created_at.desc())
            .limit(min(limit, 200))
        ).all()

    def compute_review_status(self, *, contract: Contract) -> dict:
        """Derive a guided "what to do next" view of a contract's review from signals
        the app already produces — playbook deviations, proposed redlines, open
        comments, and counterparty shares. Pure read; no state of its own."""
        db = self.db
        cid = contract.id
        stage = contract.lifecycle_stage

        # "AI reviewed" is satisfied by EITHER a structured clause/risk analysis OR a
        # playbook review — so the one-click analysis clears this step, and a playbook
        # run (which also yields deviations) counts as the deeper check.
        # Claude's own runs only: a keyword scan saved as "succeeded" before 2026-10-08 is
        # not a review either.
        playbook_reviewed = (
            db.scalar(
                select(func.count(PlaybookRun.id)).where(
                    PlaybookRun.contract_id == cid,
                    PlaybookRun.status == "succeeded",
                    PlaybookRun.model_name == "claude",
                )
            )
            or 0
        ) > 0
        clause_analyzed = (
            db.scalar(
                select(func.count(ClauseExtraction.id)).where(ClauseExtraction.contract_id == cid)
            )
            or 0
        ) > 0
        # A review that was asked for and stopped part-way is not a review: the clause scan the same
        # job finished first must not read as "AI reviewed" (contracts.auto_review).
        from app.contracts.auto_review import review_state

        auto_review = review_state(db, contract)
        review_interrupted = bool(auto_review and auto_review["state"] == "interrupted")
        ai_reviewed = playbook_reviewed or (clause_analyzed and not review_interrupted)
        # The newest playbook run, so the page can say what really happened: an AI
        # review, only a keyword scan (the AI failed or wasn't used), or nothing yet.
        # ai_reviewed can't tell these apart — clause extraction on upload alone sets it.
        # playbook_reviewed above counts only "succeeded", which a keyword scan never is.
        # A test run against a DRAFT playbook is the playbook author checking their rules,
        # not a review of this contract.
        last_run = db.scalar(
            select(PlaybookRun)
            .join(PlaybookVersion, PlaybookVersion.id == PlaybookRun.playbook_version_id)
            .where(
                PlaybookRun.org_id == contract.org_id,
                PlaybookRun.contract_id == cid,
                PlaybookVersion.status != PlaybookStatus.DRAFT,
            )
            .order_by(PlaybookRun.created_at.desc(), PlaybookRun.id.desc())
            .limit(1)
        )
        last_review = None if last_run is None else {
            "status": last_run.status,
            "source": "ai" if last_run.model_name == "claude" else "keyword",
            "contract_version_id": last_run.contract_version_id,
            # A signed copy or a no-op save is a new version with the reviewed text; the
            # page must not call that review "of an earlier version".
            "on_current_text": last_run.contract_version_id
            in same_text_version_ids(db, contract),
        }
        if review_interrupted and not playbook_reviewed:
            ai_review_detail = "The AI review was interrupted before it finished. Retry it."
        elif last_review and last_review["source"] == "keyword" and not playbook_reviewed:
            ai_review_detail = (
                "The AI playbook review didn't run — the issues shown come from a "
                "keyword scan. Run the playbook again."
            )
        elif not ai_reviewed:
            ai_review_detail = "Analyzes risks & clauses in one click"
        elif not playbook_reviewed:
            ai_review_detail = "Analysis done — run a playbook for a deeper standards check"
        else:
            ai_review_detail = None
        # The same findings the Review tab lists and the risk band is computed from: those of
        # the review of the current text, not every open row of every review ever run.
        from app.contracts.risk import current_open_findings

        findings = current_open_findings(db, contract)
        open_issues = len(findings)
        high_issues = sum(1 for d in findings if (d.severity or "").lower() in ("high", "critical"))
        pending_redlines = (
            db.scalar(
                select(func.count(ContractEdit.id)).where(
                    ContractEdit.contract_id == cid, ContractEdit.status == "proposed"
                )
            )
            or 0
        )
        open_comments = self._open_comment_count(contract_id=cid)
        blanks_left = find_blanks(self._current_text(contract))

        now = datetime.now(UTC)
        counterparty_active = (
            db.scalar(
                select(func.count(ContractShare.id)).where(
                    ContractShare.contract_id == cid,
                    ContractShare.revoked_at.is_(None),
                    ContractShare.deleted_at.is_(None),
                    or_(ContractShare.expires_at.is_(None), ContractShare.expires_at > now),
                )
            )
            or 0
        ) > 0

        # ONE gate to approval: the document must be final, i.e. every proposed
        # redline is accepted or rejected. Approvers sign off on settled text, so
        # undecided changes are the only true blocker. High-severity issues and open
        # comments are surfaced as ADVISORY signals (see checklist) but don't block —
        # high risk is handled by routing to a senior approver, not by a wall. This
        # matches how Ironclad / Juro gate the move into approval.
        ready_for_approval = stage in _PRE_APPROVAL_STAGES and pending_redlines == 0

        def _item(key, label, status, count=0, detail=None):
            return {"key": key, "label": label, "status": status, "count": count, "detail": detail}

        checklist = [
            _item(
                "ai_review", "AI review",
                "done" if ai_reviewed else "todo",
                detail=ai_review_detail,
            ),
            _item(
                "issues", "Review flagged issues",
                # Advisory — never blocks approval; high risk routes to a senior
                # approver instead. "todo" (not "blocked") keeps the one-click submit
                # enabled while still surfacing the count.
                "done" if open_issues == 0 else "todo",
                count=open_issues,
                detail=f"{high_issues} high/critical · advisory" if high_issues else None,
            ),
            _item(
                "redlines", "Resolve redlines",
                "done" if pending_redlines == 0 else "todo",
                count=pending_redlines,
            ),
            _item(
                "comments", "Resolve comments",
                "done" if open_comments == 0 else "todo",
                count=open_comments,
            ),
            _item(
                "blanks", "Fill in blanks",
                # Advisory here; sending for signature is what refuses (signatures.service).
                "done" if not blanks_left else "todo",
                count=len(blanks_left),
                detail=", ".join(blanks_left[:3]) if blanks_left else None,
            ),
            _item(
                "counterparty", "Counterparty round",
                "in_progress" if counterparty_active else "todo",
                detail="Shared — awaiting response" if counterparty_active else "Optional — send for negotiation",
            ),
        ]
        if stage in _PRE_APPROVAL_STAGES:
            checklist.append(
                _item(
                    "approval", "Submit for approval",
                    "todo" if ready_for_approval else "blocked",
                    detail=(
                        "After review"
                        if stage != ContractLifecycleStage.REVIEW
                        else ("Ready" if ready_for_approval else "Decide open redlines first")
                    ),
                )
            )
        else:
            checklist.append(_item("approval", "Submit for approval", "done"))

        # Stage-aware guidance: intake and drafting move the contract FORWARD in
        # the lifecycle (issues/redlines/comments are review-stage work); only the
        # review stage may recommend submitting for approval — never skipping it.
        if stage not in _PRE_APPROVAL_STAGES:
            next_action, next_step = None, f"Contract is in '{stage}' — review complete."
        elif not ai_reviewed:
            next_action, next_step = "run_ai", "Run an AI review to surface risks and missing clauses."
        elif stage == ContractLifecycleStage.INTAKE:
            next_action, next_step = "move_to_drafting", "Intake checks passed — move into drafting."
        elif stage == ContractLifecycleStage.DRAFTING:
            next_action, next_step = "move_to_review", "Draft ready? Send it for review."
        elif pending_redlines:
            # The one true gate: finalise the text before approval.
            next_action, next_step = (
                "resolve_redlines",
                f"Accept or reject {pending_redlines} pending redline(s) to finalise the text.",
            )
        else:
            # Redlines are decided → ready to submit. Any open high issues / comments
            # are advisory only, noted so the user can weigh them (but not blocked).
            advisories = []
            if high_issues:
                advisories.append(f"{high_issues} high-severity issue(s)")
            if open_comments:
                advisories.append(f"{open_comments} open comment(s)")
            note = (
                f" Heads up: {', '.join(advisories)} still open — review advised."
                if advisories
                else ""
            )
            next_action, next_step = (
                "submit_approval",
                f"Redlines resolved — ready to submit for approval.{note}",
            )

        return {
            "contract_id": cid,
            "lifecycle_stage": stage,
            "ai_reviewed": ai_reviewed,
            "open_issues": open_issues,
            "high_severity_issues": high_issues,
            "pending_redlines": pending_redlines,
            "open_comments": open_comments,
            "blanks": blanks_left,
            "version_approval": self._version_approval(contract),
            "counterparty_active": counterparty_active,
            "ready_for_approval": ready_for_approval,
            "next_step": next_step,
            "next_action": next_action,
            "checklist": checklist,
            "last_review": last_review,
            "auto_review": auto_review,
        }

    def _version_approval(self, contract: Contract) -> str:
        from app.contracts.lifecycle import version_approval_state

        return version_approval_state(self.db, contract)

    def _current_text(self, contract: Contract) -> str | None:
        """The text of the version the contract is on now, or None when it has none yet."""
        if not contract.current_authoritative_version_id:
            return None
        return self.db.scalar(
            select(ContractTextSnapshot.text)
            .join(ContractVersion, ContractVersion.text_snapshot_id == ContractTextSnapshot.id)
            .where(ContractVersion.id == contract.current_authoritative_version_id)
        )

    def _open_comment_count(self, *, contract_id: str) -> int:
        """Unresolved comments on the contract. Returns 0 until the comments feature
        (Phase 2) adds the table — guarded so this works before that migration."""
        try:
            from app.contracts.comments_models import ContractComment
        except Exception:
            return 0
        return (
            self.db.scalar(
                select(func.count(ContractComment.id)).where(
                    ContractComment.contract_id == contract_id,
                    ContractComment.resolved_at.is_(None),
                    ContractComment.deleted_at.is_(None),
                )
            )
            or 0
        )

    def compute_version_diff(
        self, *, contract: Contract, base_version_id: str, target_version_id: str, context: int | None = None
    ) -> dict:
        """Line-level diff between two versions' extracted text — used to show what
        the counterparty changed when they return a revision, and to compare any two
        versions (the compare screen, the chat's compare tool).

        context=None returns every line, unchanged ones included. context=N keeps only N
        unchanged lines either side of each change and replaces the rest with a single
        {"type": "gap"} line saying how many were left out, so a change late in a long
        contract is not pushed past the line limit by the pages of text before it.
        added / removed always count every changed line, even past the limit."""
        db = self.db

        def _resolve(version_id: str) -> tuple[ContractVersion, str]:
            version = db.get(ContractVersion, version_id)
            if (
                version is None
                or version.org_id != contract.org_id
                or version.contract_id != contract.id
            ):
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Contract version not found")
            snapshot = (
                db.get(ContractTextSnapshot, version.text_snapshot_id)
                if version.text_snapshot_id
                else None
            )
            return version, (snapshot.text if snapshot and snapshot.text else "")

        base_version, base_text = _resolve(base_version_id)
        target_version, target_text = _resolve(target_version_id)

        base_lines = base_text.splitlines()
        target_lines = target_text.splitlines()
        lines: list[dict] = []
        added = removed = 0
        truncated = False

        def emit(kind: str, text: str) -> None:
            nonlocal truncated
            if truncated:
                return
            if len(lines) >= _DIFF_MAX_LINES:
                truncated = True
                return
            lines.append({"type": kind, "text": text})

        def unchanged(block: list[str], *, first: bool, last: bool) -> None:
            if context is None:
                for text in block:
                    emit("context", text)
                return
            if first and last:
                return  # nothing changed at all: nothing to show
            keep_head = 0 if first else context
            keep_tail = 0 if last else context
            if len(block) <= keep_head + keep_tail:
                for text in block:
                    emit("context", text)
                return
            for text in block[:keep_head]:
                emit("context", text)
            skipped = len(block) - keep_head - keep_tail
            emit("gap", f"{skipped} unchanged line{'' if skipped == 1 else 's'}")
            for text in block[len(block) - keep_tail :]:
                emit("context", text)

        opcodes = difflib.SequenceMatcher(a=base_lines, b=target_lines, autojunk=False).get_opcodes()
        for index, (tag, i1, i2, j1, j2) in enumerate(opcodes):
            if tag in ("delete", "replace"):
                removed += i2 - i1
                for text in base_lines[i1:i2]:
                    emit("remove", text)
            if tag in ("insert", "replace"):
                added += j2 - j1
                for text in target_lines[j1:j2]:
                    emit("add", text)
            if tag == "equal":
                unchanged(base_lines[i1:i2], first=index == 0, last=index == len(opcodes) - 1)

        return {
            "base_version_id": base_version_id,
            "base_version_number": base_version.version_number,
            "target_version_id": target_version_id,
            "target_version_number": target_version.version_number,
            "added": added,
            "removed": removed,
            "truncated": truncated,
            "lines": lines,
        }

    # --- Contract parties (signers) ------------------------------------------
    def list_contract_parties(self, *, contract: Contract) -> list[ContractParty]:
        return list(
            self.db.scalars(
                select(ContractParty)
                .where(
                    ContractParty.org_id == contract.org_id,
                    ContractParty.contract_id == contract.id,
                )
                .order_by(ContractParty.name)
            ).all()
        )

    def add_contract_party(
        self,
        *,
        contract: Contract,
        user: User,
        name: str,
        contact_email: str | None = None,
        party_type: str | None = None,
    ) -> ContractParty:
        db = self.db
        if not name or not name.strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Party name is required")
        party = ContractParty(
            org_id=contract.org_id,
            contract_id=contract.id,
            name=name.strip(),
            party_type=(party_type.strip() if party_type else None),
            contact_email=(contact_email.strip().lower() if contact_email else None),
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        db.add(party)
        db.commit()
        db.refresh(party)
        return party

    def delete_contract_party(self, *, contract: Contract, party_id: str) -> None:
        db = self.db
        party = db.get(ContractParty, party_id)
        if party is None or party.org_id != contract.org_id or party.contract_id != contract.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Party not found")
        db.delete(party)
        db.commit()

    def list_signer_options(self, *, contract: Contract) -> list[dict]:
        """Valid signature recipients for the contract — its parties (with an email)
        plus active org users. Mirrors the signature allowlist, so the picker can't
        offer anyone the send would reject."""
        options: dict[str, dict] = {}
        for party in self.list_contract_parties(contract=contract):
            if party.contact_email:
                options[party.contact_email.lower()] = {
                    "name": party.name,
                    "email": party.contact_email,
                    "kind": "party",
                }
        for member in self.db.scalars(
            select(User).where(
                User.org_id == contract.org_id, User.status == UserStatus.ACTIVE
            )
        ):
            options.setdefault(
                member.email.lower(),
                {"name": member.full_name or member.email, "email": member.email, "kind": "user"},
            )
        return list(options.values())


def list_counterparty_directory(db: Session, *, org_id: str, q: str | None = None) -> list[dict]:
    """Org-wide, distinct-by-name counterparty directory for the intake
    form's look-up — merges ``ContractParty(party_type='counterparty')`` rows
    (which may carry a contact email) with any ``Contract.counterparty_name``
    that never got a party row of its own, so a counterparty someone only
    ever typed into the contract header still shows up as a suggestion.
    Not per-contract-access-filtered: a counterparty's name is an org-wide
    lookup value, the same trust level as picking from an assignee list."""
    needle = f"%{q.strip().lower()}%" if q and q.strip() else None

    party_query = select(ContractParty.name, ContractParty.contact_email).where(
        ContractParty.org_id == org_id, ContractParty.party_type == "counterparty",
    )
    if needle:
        party_query = party_query.where(func.lower(ContractParty.name).like(needle))
    by_name: dict[str, str | None] = {}
    for name, email in db.execute(party_query.order_by(ContractParty.name)).all():
        if name and name not in by_name:
            by_name[name] = email

    contract_query = select(Contract.counterparty_name).where(
        Contract.org_id == org_id, Contract.counterparty_name.is_not(None), Contract.deleted_at.is_(None),
    )
    if needle:
        contract_query = contract_query.where(func.lower(Contract.counterparty_name).like(needle))
    for (name,) in db.execute(contract_query.distinct()).all():
        if name and name not in by_name:
            by_name[name] = None

    return [
        {"name": name, "contact_email": email}
        for name, email in sorted(by_name.items(), key=lambda item: item[0].lower())
    ][:50]


# --- DI-MIGRATION: temporary wrappers ---------------------------------------
# Every function below is a thin delegate to ContractService, kept so the ~40
# other files that import these names directly keep working unchanged while
# they're migrated to Depends(get_contract_service) in their own passes.
# Tracked in backend/DI_MIGRATION.md — remove once no importers remain.

def get_contract_for_user(db: Session, *, contract_id: str, user: User, edit: bool = False) -> Contract:
    return ContractService(db).get_contract_for_user(contract_id=contract_id, user=user, edit=edit)


def list_contracts_for_user(
    db: Session, *, user: User, limit: int = 100, offset: int = 0
) -> list[Contract]:
    return ContractService(db).list_contracts_for_user(user=user, limit=limit, offset=offset)


def update_contract_metadata(
    db: Session, *, contract: Contract, user: User, updates: dict, request_id: str | None = None
) -> Contract:
    return ContractService(db).update_contract_metadata(
        contract=contract, user=user, updates=updates, request_id=request_id
    )


def list_contract_stage_history(db: Session, *, contract: Contract) -> list[ContractStageHistory]:
    return ContractService(db).list_contract_stage_history(contract=contract)


def list_contract_activity(db: Session, *, contract: Contract, limit: int = 100) -> list[ResourceTimelineEvent]:
    return ContractService(db).list_contract_activity(contract=contract, limit=limit)


def compute_review_status(db: Session, *, contract: Contract) -> dict:
    return ContractService(db).compute_review_status(contract=contract)


def compute_version_diff(
    db: Session, *, contract: Contract, base_version_id: str, target_version_id: str, context: int | None = None
) -> dict:
    return ContractService(db).compute_version_diff(
        contract=contract, base_version_id=base_version_id, target_version_id=target_version_id, context=context
    )


def list_contract_parties(db: Session, *, contract: Contract) -> list[ContractParty]:
    return ContractService(db).list_contract_parties(contract=contract)


def add_contract_party(
    db: Session,
    *,
    contract: Contract,
    user: User,
    name: str,
    contact_email: str | None = None,
    party_type: str | None = None,
) -> ContractParty:
    return ContractService(db).add_contract_party(
        contract=contract, user=user, name=name, contact_email=contact_email, party_type=party_type
    )


def delete_contract_party(db: Session, *, contract: Contract, party_id: str) -> None:
    return ContractService(db).delete_contract_party(contract=contract, party_id=party_id)


def list_signer_options(db: Session, *, contract: Contract) -> list[dict]:
    return ContractService(db).list_signer_options(contract=contract)
