"""Who raised a notice: us or them (spec 018, Addendum A2.2).

Code decides from OUR side in the court record (or the notice's own parties), and falls back
to the direction. A person's choice sticks (`raised_by_source == "person"`); sending null
hands the decision back to Aegis. No function here commits.

Backfill, once by hand after deploy:
    docker compose exec backend python -m app.notices.raised_by --backfill
"""

from __future__ import annotations

from sqlalchemy import select

from app.auth.models import User
from app.notices import history
from app.notices.checks import normalize_entity_name
from app.notices.models import Notice
from app.parties.models import LegalEntity

FILER_ROLES = {"petitioner", "complainant", "appellant", "applicant", "plaintiff"}
OTHER_ROLES = {"respondent", "accused", "defendant", "opposite party"}


def _party(p) -> tuple[str, str] | None:
    """(name, lower-cased role) from a stored party: {name, role} or a bare name."""
    if isinstance(p, str):
        return (p, "other") if p.strip() else None
    if isinstance(p, dict) and p.get("name"):
        return p["name"], str(p.get("role") or "other").lower()
    return None


def decide(*, direction: str, our_names: list[str], parties: list) -> tuple[str, str]:
    """Pure. -> (raised_by, plain reason)."""
    keys = {normalize_entity_name(n) for n in our_names}
    rows = [r for r in map(_party, parties or []) if r]
    ours = [r for r in rows if normalize_entity_name(r[0]) in keys]
    if ours and all(role in FILER_ROLES for _, role in ours):
        return "us", f"{ours[0][0]} is the {ours[0][1]} in the court record."
    if ours and all(role in OTHER_ROLES for _, role in ours):
        other = next((r for r in rows if r not in ours), None)
        tail = f"; {other[0]} is the {other[1]}" if other else ""
        return "them", f"{ours[0][0]} is the {ours[0][1]}{tail}."
    if direction == "sent":
        return "us", "We sent this notice."
    return "them", "We received this notice."


def _decision(db, notice: Notice) -> tuple[str, str]:
    from app.notices.court.matching import _our_names
    from app.notices.court.models import CourtCase

    case = db.get(CourtCase, notice.court_case_id) if notice.court_case_id else None
    parties = case.parties if case is not None and case.parties else notice.parties
    names = _our_names(db, notice)
    if not names and notice.legal_entity_id is None:
        names = [n for e in db.scalars(select(LegalEntity).where(
            LegalEntity.org_id == notice.org_id, LegalEntity.active.is_(True)))
            for n in [e.name, *(e.aliases or [])] if isinstance(n, str) and n.strip()]
    return decide(direction=notice.direction, our_names=names, parties=parties or [])


def refresh(db, notice: Notice, *, actor_user_id: str | None) -> None:
    """Re-decide an `auto` notice; write (and record) only when something changed."""
    if notice.raised_by_source == "person":
        return
    value, reason = _decision(db, notice)
    old = notice.raised_by
    if (value, reason) != (old, notice.raised_by_reason):
        notice.raised_by, notice.raised_by_reason = value, reason
        if value != old:
            history.record(db, notice, action="notice.raised_by_decided", kind="raised_by_decided",
                           actor_user_id=actor_user_id, body=reason,
                           before={"raised_by": old}, after={"raised_by": value})
    _attach(db, notice, actor_user_id)  # the workflow follows who raised it (a no-op when unchanged)


def set_by_person(db, notice: Notice, value: str | None, *, actor_user_id: str) -> None:
    """us/them: a person's word, kept. None: back to Aegis."""
    before = {"raised_by": notice.raised_by, "raised_by_source": notice.raised_by_source}
    if value is None:
        notice.raised_by_source = "auto"
        _redecide(db, notice)
    else:
        user = db.get(User, actor_user_id)
        notice.raised_by, notice.raised_by_source = value, "person"
        notice.raised_by_reason = f"Set by {user.full_name if user else 'a person'}."
    after = {"raised_by": notice.raised_by, "raised_by_source": notice.raised_by_source}
    if after != before:
        _attach(db, notice, actor_user_id)
        history.record(db, notice, action="notice.raised_by_changed", kind="raised_by_changed",
                       actor_user_id=actor_user_id, body=notice.raised_by_reason or "",
                       before=before, after=after)


def _attach(db, notice: Notice, actor_user_id: str | None) -> None:
    from app.notices import workflow

    workflow.attach(db, notice, actor_user_id=actor_user_id)


def _redecide(db, notice: Notice) -> None:
    notice.raised_by, notice.raised_by_reason = _decision(db, notice)


def backfill(db) -> int:
    """Re-decide every auto notice that has a court case or roled parties."""
    n = 0
    ids = db.scalars(select(Notice.id).where(
        Notice.raised_by_source == "auto", Notice.deleted_at.is_(None))).all()
    for nid in ids:
        notice = db.get(Notice, nid)
        if notice.court_case_id or any(isinstance(p, dict) and p.get("role") for p in notice.parties or []):
            refresh(db, notice, actor_user_id=None)
            n += 1
            if n % 200 == 0:
                db.commit()
    db.commit()
    return n


if __name__ == "__main__":
    import sys

    from app.core.database import SessionLocal

    if "--backfill" not in sys.argv:
        raise SystemExit("usage: python -m app.notices.raised_by --backfill")
    with SessionLocal() as session:
        print(f"re-decided {backfill(session)} notices")
