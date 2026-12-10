"""Clear the court-search data on a dev stack so the user can start fresh (A3.13, D7).

    python -m app.notices.court.reset_dev            # dry run: prints, deletes nothing
    python -m app.notices.court.reset_dev --apply    # deletes, one transaction per org

Deletes court-search candidates, notices found by court search (source='discovery', not on legal
hold) with their deadlines / events / documents / court facts / match candidates / workflow pins,
and the court cases no notice points at any more (with orders, sync runs, changes). Paper notices
(source != 'discovery'), the audit log and the provider spend ledger are kept (the ledger's links
clear themselves through their FKs). Refused in production. A second run finds nothing.
"""

from __future__ import annotations

import argparse
import logging
import sys

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.audit import write_audit_log
from app.core.config import settings
from app.core.database import SessionLocal
from app.intake.models import IntakeRequest
from app.integrations.storage import storage_service
from app.notices.court.models import (
    CourtCase,
    CourtCaseCandidate,
    CourtCaseChange,
    CourtCaseOrder,
    CourtSyncRun,
)
from app.notices.models import (
    Notice,
    NoticeCourtFact,
    NoticeDeadline,
    NoticeDocument,
    NoticeEvent,
)
from app.organizations.models import Organization

log = logging.getLogger(__name__)


def plan(db: Session, org_id: str) -> dict[str, list[str]]:
    """The ids that `apply` would delete, plus what is kept or unlinked."""
    ids = lambda q: list(db.scalars(q))
    discovery = (Notice.org_id == org_id) & (Notice.source == "discovery")
    notices = ids(select(Notice.id).where(discovery, Notice.legal_hold.is_(False)))
    held = ids(select(Notice.id).where(discovery, Notice.legal_hold.is_(True)))
    candidates = ids(
        select(CourtCaseCandidate.id).where(
            CourtCaseCandidate.org_id == org_id,
            (CourtCaseCandidate.purpose == "discovery")
            | CourtCaseCandidate.notice_id.in_(notices),
        )
    )
    by_notice = lambda m: ids(select(m.id).where(m.notice_id.in_(notices)))
    docs = by_notice(NoticeDocument)
    still_linked = select(Notice.court_case_id).where(
        Notice.court_case_id.is_not(None), Notice.id.not_in(notices)
    )
    cases = ids(select(CourtCase.id).where(CourtCase.org_id == org_id, CourtCase.id.not_in(still_linked)))
    orders = ids(select(CourtCaseOrder.id).where(CourtCaseOrder.court_case_id.in_(cases)))
    return {
        "candidates": candidates,
        "notices": notices,
        "deadlines": by_notice(NoticeDeadline),
        "events": by_notice(NoticeEvent),
        "court_facts": by_notice(NoticeCourtFact),
        "documents": docs,
        "workflow_pins": ids(select(Notice.id).where(Notice.id.in_(notices), Notice.workflow_id.is_not(None))),
        "unlinked_requests": ids(select(IntakeRequest.id).where(IntakeRequest.notice_id.in_(notices))),
        "orphan_cases": cases,
        "orders": orders,
        "sync_runs": ids(select(CourtSyncRun.id).where(CourtSyncRun.court_case_id.in_(cases))),
        "changes": ids(select(CourtCaseChange.id).where(CourtCaseChange.court_case_id.in_(cases))),
        "kept_legal_hold": held,
    }


# Counted for the report but removed by their parent row or an FK, not by a delete of their own.
_NOT_DELETED = {"workflow_pins", "unlinked_requests", "kept_legal_hold"}


def apply(db: Session, org_id: str) -> tuple[dict[str, int], list[str]]:
    """Delete the plan in FK order, audit it, and return (counts, storage keys to remove).

    The caller commits, then removes the bytes: a failed commit must not lose files.
    """
    p = plan(db, org_id)
    counts = {k: len(v) for k, v in p.items()}
    if not any(counts[k] for k in counts if k not in _NOT_DELETED):
        return counts, []
    from app.contract_files.models import StorageObject

    storage_ids = list(db.scalars(select(NoticeDocument.storage_object_id).where(NoticeDocument.id.in_(p["documents"]))))
    storage_ids += [
        s for s in db.scalars(select(CourtCaseOrder.storage_object_id).where(CourtCaseOrder.id.in_(p["orders"]))) if s
    ]
    keys = list(db.scalars(select(StorageObject.storage_key).where(StorageObject.id.in_(storage_ids))))
    for model, key in (
        (CourtCaseCandidate, "candidates"),
        (NoticeDeadline, "deadlines"),
        (NoticeEvent, "events"),
        (NoticeCourtFact, "court_facts"),
        (NoticeDocument, "documents"),
        (Notice, "notices"),
        (CourtCaseChange, "changes"),
        (CourtCaseOrder, "orders"),
        (CourtSyncRun, "sync_runs"),
        (CourtCase, "orphan_cases"),
        (StorageObject, None),
    ):
        match = storage_ids if key is None else p[key]
        db.execute(delete(model).where(model.id.in_(match)).execution_options(synchronize_session=False))
    write_audit_log(
        db, action="notices.dev_reset", resource_type="court_sync", org_id=org_id, metadata=counts
    )
    return counts, keys


def _print(org_id: str, p: dict[str, list[str]]) -> None:
    print(f"org {org_id}")
    for k, v in p.items():
        if v:
            print(f"  {k}: {len(v)}  first ids: {', '.join(v[:50])}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="delete (default is a dry run)")
    args = ap.parse_args(argv)
    if settings.environment == "production":
        print("Refused: this deletes data and never runs in production.", file=sys.stderr)
        return 2
    removed = False
    with SessionLocal() as db:
        for org_id in list(db.scalars(select(Organization.id))):
            if not args.apply:
                p = plan(db, org_id)
                if any(v for k, v in p.items() if k not in _NOT_DELETED):
                    _print(org_id, p)
                    removed = True
                continue
            counts, keys = apply(db, org_id)
            db.commit()
            for key in keys:
                try:
                    storage_service.delete_bytes_permanently(key)
                except Exception:
                    log.warning("reset_dev: could not remove stored bytes %s", key, exc_info=True)
            if any(v for k, v in counts.items() if k not in _NOT_DELETED):
                removed = True
                print(f"org {org_id}: deleted {counts}")
    print("Nothing to delete." if not removed else ("Done." if args.apply else "Dry run: nothing deleted."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
