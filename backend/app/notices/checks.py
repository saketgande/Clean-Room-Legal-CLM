"""The four code checks that decide whether a read notice can be routed (spec 018).

Code decides; the AI only suggested the values. A failed check puts the notice in a
queue (Needs review, Confirm match) instead of guessing. A reviewer who confirms a
category and entity settles the notice as "reviewed" whatever (c)/(d) say.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import func, select

from app.core.database import utcnow
from app.notices import history
from app.notices.models import Notice, NoticeCategory, NoticeDeadline
from app.parties.models import LegalEntity

_SUFFIXES = {"limited": "ltd", "private": "pvt", "company": "co", "corporation": "corp", "incorporated": "inc"}


def normalize_entity_name(name: str) -> str:
    """Casefold, strip punctuation, collapse spaces, shorten legal suffix words."""
    words = re.sub(r"[^\w\s]", " ", (name or "").casefold()).split()
    return " ".join(_SUFFIXES.get(w, w) for w in words)


@dataclass
class EntityMatch:
    legal_entity_id: str | None
    matched_name: str | None
    candidates: list[tuple[str, str]] = field(default_factory=list)


def match_entity(db, org_id: str, name: str | None) -> EntityMatch:
    """Exact normalized equality against each active entity's name and aliases.
    Exactly one entity matches -> matched; several -> candidates only (a person picks)."""
    key = normalize_entity_name(name or "")
    if not key:
        return EntityMatch(None, None)
    hits = []
    for e in db.scalars(select(LegalEntity).where(LegalEntity.org_id == org_id, LegalEntity.active.is_(True))):
        names = [e.name, *(e.aliases or [])]
        if any(normalize_entity_name(n) == key for n in names if isinstance(n, str)):
            hits.append((e.id, e.name))
    if len(hits) == 1:
        return EntityMatch(hits[0][0], hits[0][1], hits)
    return EntityMatch(None, None, hits)


def _addressed_to(notice: Notice) -> str | None:
    v = (notice.reading or {}).get("addressed_to")
    return v.get("value") if isinstance(v, dict) else v


def _check(key: str, passed: bool, ok: str, bad: str) -> dict:
    return {"key": key, "passed": passed, "detail": ok if passed else bad}


def evaluate_checks(db, notice: Notice) -> list[dict]:
    """[{key, passed, detail}] in order entity, category, deadline, court_case; a failed
    reading comes first."""
    out: list[dict] = []
    if (notice.reading or {}).get("status") == "failed":
        out.append(_check("reading", False, "", notice.review_reason or "The notice could not be read."))

    # A case file opened from the court record: identity was confirmed when it was opened and the
    # court record owns the dates ("Unavailable" is honest), so the entity and deadline checks pass.
    court_found = notice.source == "discovery" and notice.court_case_id is not None

    # (a) an entity is set AND the AI's addressee matched exactly it (or a person chose it)
    entity_ok = notice.legal_entity_id is not None
    if entity_ok and not court_found and notice.reviewed_at is None and notice.direction == "received":
        entity_ok = match_entity(db, notice.org_id, _addressed_to(notice)).legal_entity_id == notice.legal_entity_id
    out.append(_check("entity", entity_ok, "The addressed entity matches one of ours.",
                      "The notice could not be matched to exactly one of our legal entities."))

    # (b) a category that is still active
    cat_ok = bool(notice.category_id) and bool(db.scalar(select(func.count()).select_from(NoticeCategory).where(
        NoticeCategory.id == notice.category_id, NoticeCategory.org_id == notice.org_id,
        NoticeCategory.active.is_(True))))
    out.append(_check("category", cat_ok, "A category is set.", "No active category is set."))

    # (c) a notice/hearing deadline exists, or the linked case lists a next hearing
    dl_ok = bool(db.scalar(select(func.count()).select_from(NoticeDeadline).where(
        NoticeDeadline.notice_id == notice.id, NoticeDeadline.kind.in_(("notice", "hearing")),
        NoticeDeadline.superseded_at.is_(None), NoticeDeadline.cancelled_at.is_(None))))
    dl_ok = dl_ok or court_found
    if not dl_ok and notice.court_case_id:
        from app.notices.court.models import CourtCase

        case = db.get(CourtCase, notice.court_case_id)
        dl_ok = bool(case and case.next_hearing_date)
    out.append(_check("deadline", dl_ok, "A deadline is on file.", "No deadline could be counted; a person must set one."))

    # (d) no court reference, or the case is linked, or a person left it unlinked
    has_ref = bool(notice.printed_cnr or notice.case_number)
    court_ok = (not has_ref) or notice.court_case_id is not None or notice.court_match_state == "left_unlinked"
    out.append(_check("court_case", court_ok, "No court case needs confirming.",
                      "The court case this notice names has not been confirmed."))
    return out


def confirm_review(db, notice: Notice, *, actor_user_id: str) -> None:
    """Reviewer confirm: needs category + entity; settles as reviewed regardless of (c)/(d)
    and turns a pending court match into left_unlinked (recorded). Caller commits."""
    notice.review_state, notice.reviewed_by_user_id, notice.reviewed_at = "reviewed", actor_user_id, utcnow()
    notice.failed_checks = []
    if notice.court_match_state == "needs_confirmation":
        notice.court_match_state = "left_unlinked"
        history.record(db, notice, action="notice.court.left_unlinked", kind="case_left_unlinked",
                       actor_user_id=actor_user_id, body="Reviewer left the court match unlinked")
    history.record(db, notice, action="notice.reviewed", kind="reviewed", actor_user_id=actor_user_id,
                   body="Reviewed and confirmed by a person")


def settle_review(db, notice: Notice, *, actor_user_id: str | None) -> None:
    """Run the checks, set failed_checks and review_state (passed | needs_review), record,
    and route on pass when nobody owns the notice. A reviewed notice stays reviewed.
    No commit."""
    if notice.review_state == "not_applicable":
        return
    from app.notices import raised_by  # raised_by imports this module's name rule

    raised_by.refresh(db, notice, actor_user_id=actor_user_id)
    results = evaluate_checks(db, notice)
    failed = [r["key"] for r in results if not r["passed"]]
    reviewed = notice.review_state == "reviewed"
    notice.failed_checks = [] if reviewed else failed
    if not reviewed:
        notice.review_state = "needs_review" if failed else "passed"
    history.record(db, notice, action="notice.checks_evaluated",
                   kind="checks_failed" if failed and not reviewed else "checks_passed",
                   actor_user_id=actor_user_id,
                   body="Checks failed: " + ", ".join(failed) if failed and not reviewed else "All checks passed",
                   after={"checks": results})
    if (reviewed or not failed) and notice.owner_user_id is None:
        from app.notices.routing import route_notice

        route_notice(db, notice, actor_user_id=actor_user_id)
