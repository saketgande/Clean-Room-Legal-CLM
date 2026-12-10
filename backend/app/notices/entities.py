"""Entities page (spec 018 A2.5): one overview over the legal entities and their court searches,
plus "Search courts now". Names themselves are still edited through search_names / Admin."""

from __future__ import annotations

from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select

from app.auth.models import User
from app.core.config import settings
from app.core.database import utcnow
from app.jobs.models import JobRun
from app.notices import schemas as s
from app.notices.court import discovery, policy
from app.notices.court import service as court_service
from app.notices.court.models import CourtCaseCandidate as Cand
from app.notices.court.models import CourtProviderCall as Call
from app.notices.court.provider_calls import court_mode, is_blocked
from app.parties.models import LegalEntity

REFUSED = "The court data key was refused. An admin must check it."


def _status(db, org_id: str) -> s.EntitySearchStatus:
    on = court_mode() != "off" and not is_blocked(db, org_id)
    reason = None
    if court_mode() == "off":
        reason = court_service.SWITCHED_OFF
    elif not on:
        reason = REFUSED
    return s.EntitySearchStatus(on=on, schedule="Every day 07:00 IST", reason=reason,
                                price_per_search_inr=policy.PRICES[settings.ecourts_plan]["search"])


def _pages_per_name(run: JobRun | None) -> float:
    done = [n.get("pages", 0) for n in ((run.metadata_json or {}).get("names") or [])
            if n.get("state") == "done"] if run is not None else []
    return round(sum(done) / len(done), 1) if done else float(policy.PAGES_PER_NAME_GUESS)


def overview(db, user: User) -> s.NoticeEntitiesOverview:
    org = user.org_id
    rows = db.scalars(select(LegalEntity).where(LegalEntity.org_id == org, LegalEntity.active.is_(True))
                      .order_by(func.lower(LegalEntity.name))).all()
    dis = (Cand.org_id == org, Cand.purpose == "discovery")
    counts: dict[str, dict] = {}
    for eid, status, ident, n in db.execute(select(Cand.legal_entity_id, Cand.status, Cand.identification, func.count())
                                            .where(*dis).group_by(Cand.legal_entity_id, Cand.status,
                                                                  Cand.identification)):
        c = counts.setdefault(eid, {"cases": 0, "to_review": 0, "confirmed": 0})
        c["cases"] += n
        c["to_review"] += n if status == "pending" and ident == "needs_review" else 0
        c["confirmed"] += n if status == "confirmed" else 0
    runs: dict[str, list[JobRun]] = {}  # newest first
    for r in db.scalars(select(JobRun).where(
            JobRun.org_id == org, JobRun.job_type == discovery.JOB_TYPE, JobRun.resource_type == "legal_entity")
            .order_by(JobRun.created_at.desc(), JobRun.id.desc())):
        runs.setdefault(r.resource_id, []).append(r)
    cost = dict(db.execute(select(Call.legal_entity_id, func.coalesce(func.sum(Call.cost_inr), 0)).where(
        Call.org_id == org, Call.purpose == "discovery", Call.legal_entity_id.is_not(None),
        Call.called_at >= utcnow() - timedelta(days=30)).group_by(Call.legal_entity_id)).all())
    who = court_service._names(db, {e.created_by_user_id for e in rows})
    out = []
    for e in rows:
        mine = runs.get(e.id, [])
        finished = next((r for r in mine if r.finished_at is not None), None)
        c = counts.get(e.id, {})
        out.append(s.NoticeEntity(
            id=e.id, name=e.name, aliases=list(e.aliases or []), updated_at=e.updated_at,
            added_by=who.get(e.created_by_user_id), monitored=bool(mine), cases=c.get("cases", 0),
            to_review=c.get("to_review", 0), confirmed=c.get("confirmed", 0), pages_per_name=_pages_per_name(finished),
            last_run=discovery.run_view(mine[0]) if mine else None, cost_30d_inr=float(cost.get(e.id, 0) or 0)))
    return s.NoticeEntitiesOverview(search=_status(db, org), entities=out)


def search_now(db, user: User, entity_id: str) -> s.DiscoveryStart:
    """A person's search: every year, every page, per confirmed name (a background run)."""
    e = db.get(LegalEntity, entity_id)
    if e is None or e.org_id != user.org_id or not e.active:
        raise HTTPException(404, "Legal entity not found")
    st = _status(db, user.org_id)
    if not st.on:
        return s.DiscoveryStart(started=False, reason=st.reason, run=None)
    job, created = discovery.start(db, user.org_id, e.id, actor_user_id=user.id, all_years=True)
    return s.DiscoveryStart(started=created, reason=None if created else "A search for this entity is already running.",
                            run=discovery.run_view(job))
