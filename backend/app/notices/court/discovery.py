"""Discovery of cases (spec 018 A3.6): a person's search pages through EVERY result for each
confirmed name; the 07:00 IST daily run keeps the 30-day floor and covers only entities someone
has searched. A run is a `JobRun` (`court_discovery`); progress and totals live in its metadata.

Every hit becomes (or refreshes) one `court_case_candidate` per CNR: duplicates across names are
merged, every name that hit is kept, the search row's free fields are stored, and `identify.score`
rates it. The AI is never asked here: the identification job (T074) confirms the identified band
and explains the needs_review band. Commits per page, so a later failure keeps the earlier finds.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.ai.outcomes import PlainError, SetupError, failure_from_exception
from app.core.audit import write_audit_log
from app.core.config import settings
from app.core.database import utcnow
from app.core.enums import JobStatus
from app.integrations import ecourts as ec
from app.jobs.models import JobRun
from app.jobs.service import create_job, dispatch_job
from app.notices import schemas as s
from app.notices.court import identify, policy
from app.notices.court.models import CourtCase, CourtCaseCandidate
from app.notices.court.provider_calls import (
    CourtCalls,
    CourtSyncOff,
    ProviderBlocked,
    court_mode,
    is_blocked,
)
from app.notices.models import Notice
from app.parties.models import LegalEntity

log = logging.getLogger(__name__)
JOB_TYPE = "court_discovery"
SAME_RESULTS = "The provider sent the same results again, so paging stopped."
REFUSED = "The court data key was refused. An admin must check it."
NO_CREDITS = "The court data account is out of credits. Add credits, then search again."
# Plain sentence per provider code, for a name that failed (never the raw error text).
_CODE_SENTENCE = {
    "PROVIDER_DOWN": "The court data service did not answer.",
    "FORMAT_CHANGED": "The court data service changed its answer format.",
    "CASE_NOT_FOUND": "The court data service found nothing for this search.",
}


def is_similar_name(our_names: list[str], party: str) -> bool:
    """True when the party is not (after normalising) exactly one of our names."""
    return identify.core(party) not in {identify.core(n) for n in our_names}


# ---- starting a run -------------------------------------------------------------------------------------


def _names(entity: LegalEntity) -> list[str]:
    """Entity name + confirmed aliases, one per distinct core."""
    out, seen = [], set()
    for n in [entity.name, *(entity.aliases or [])]:
        if isinstance(n, str) and n.strip() and identify.core(n) not in seen:
            seen.add(identify.core(n))
            out.append(" ".join(n.split()))
    return out


def latest_run(db, org_id: str, entity_id: str) -> JobRun | None:
    return db.scalar(select(JobRun).where(
        JobRun.org_id == org_id, JobRun.job_type == JOB_TYPE, JobRun.resource_type == "legal_entity",
        JobRun.resource_id == entity_id).order_by(JobRun.created_at.desc(), JobRun.id.desc()).limit(1))


def monitored_entity_ids(db, org_id: str) -> set[str]:
    return set(db.scalars(select(JobRun.resource_id).where(
        JobRun.org_id == org_id, JobRun.job_type == JOB_TYPE, JobRun.resource_type == "legal_entity").distinct()))


def start(db, org_id: str, entity_id: str, *, actor_user_id: str | None, all_years: bool) -> tuple[JobRun, bool]:
    """(run, created). A queued or running run of that entity is returned as it is."""
    live = db.scalar(select(JobRun).where(
        JobRun.org_id == org_id, JobRun.job_type == JOB_TYPE, JobRun.resource_type == "legal_entity",
        JobRun.resource_id == entity_id, JobRun.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))
        .order_by(JobRun.created_at.desc()).limit(1))
    if live is not None:
        return live, False
    entity = db.get(LegalEntity, entity_id)
    names = _names(entity) if entity is not None and entity.org_id == org_id else []
    attempt = db.query(JobRun).filter(
        JobRun.org_id == org_id, JobRun.job_type == JOB_TYPE, JobRun.resource_id == entity_id).count()
    job = create_job(
        db, org_id=org_id, job_type=JOB_TYPE, resource_type="legal_entity", resource_id=entity_id,
        created_by_user_id=actor_user_id, idempotency_key=f"{JOB_TYPE}:{entity_id}:{attempt}",
        metadata={"all_years": all_years, "names": [
            {"name": n, "pages": 0, "results": 0, "state": "pending", "note": None} for n in names],
            **_blank_totals()})
    write_audit_log(db, action="court_discovery.started", resource_type="legal_entity", resource_id=entity_id,
                    org_id=org_id, actor_user_id=actor_user_id,
                    metadata={"job_id": job.id, "all_years": all_years, "names": names})
    db.commit()  # the worker must find the row
    dispatch_job(db, job=job)
    db.commit()  # persist the task id
    return job, True


def _blank_totals() -> dict:
    return {"searches": 0, "results": 0, "distinct": 0, "new_cases": 0, "already_on_file": 0, "identified": 0,
            "needs_review": 0, "unlikely": 0, "cost_inr": 0.0}


def run_all(db, *, today: date) -> dict:
    """The daily beat: the 30-day run for every monitored, active entity. No lock: each entity's run is
    single-flight in `start`."""
    from app.organizations.models import Organization

    out = {"started": 0, "skipped": 0}
    if court_mode() == "off":
        return {**out, "skipped_reason": "gate_closed"}
    for org_id in db.scalars(select(Organization.id)).all():
        if is_blocked(db, org_id):
            continue
        ids = monitored_entity_ids(db, org_id)
        for e in db.scalars(select(LegalEntity).where(
                LegalEntity.org_id == org_id, LegalEntity.active.is_(True), LegalEntity.id.in_(ids or {""}))):
            try:
                _, created = start(db, org_id, e.id, actor_user_id=None, all_years=False)
            except Exception:
                log.exception("could not start discovery for entity %s", e.id)
                db.rollback()
                continue
            out["started" if created else "skipped"] += 1
    return out


# ---- the run --------------------------------------------------------------------------------------------


def _on_file(db, org_id: str, cnrs: list[str]) -> set[str]:
    """CNRs that already have a live case file."""
    return set(db.scalars(select(CourtCase.provider_case_id).join(Notice, Notice.court_case_id == CourtCase.id).where(
        CourtCase.org_id == org_id, CourtCase.provider_case_id.in_(cnrs), Notice.org_id == org_id,
        Notice.deleted_at.is_(None))))


def _load(db, org_id: str, cnr: str) -> CourtCaseCandidate | None:
    return db.scalar(select(CourtCaseCandidate).where(
        CourtCaseCandidate.org_id == org_id, CourtCaseCandidate.provider_case_id == cnr,
        CourtCaseCandidate.purpose == "discovery").with_for_update())


def _fill(cand: CourtCaseCandidate, h: ec.ProviderCaseSummary) -> None:
    cand.court_level, cand.court_name, cand.case_number, cand.case_type = (
        h.court_level, h.court_name, h.case_number, h.case_type)
    cand.filing_year, cand.filing_date, cand.parties = h.filing_year, h.filing_date, [p.model_dump() for p in h.parties]
    cand.case_status, cand.registration_date = h.case_status, h.registration_date
    cand.next_hearing_date, cand.decision_date = h.next_hearing_date, h.decision_date
    cand.retrieved_at = utcnow()


def _merge(db, org_id: str, entity: LegalEntity, name: str, h: ec.ProviderCaseSummary, rules: dict) -> tuple[
        CourtCaseCandidate | None, bool]:
    """Upsert one hit. (candidate to score, inserted). None = another entity's or already decided."""
    cand = _load(db, org_id, h.cnr)
    inserted = False
    if cand is None:
        try:
            with db.begin_nested():
                cand = CourtCaseCandidate(
                    org_id=org_id, purpose="discovery", legal_entity_id=entity.id, provider_case_id=h.cnr,
                    matched_name=name, status="pending", matched_aliases=[], parties=[])
                db.add(cand)
        except IntegrityError:  # another run found it first
            cand = _load(db, org_id, h.cnr)
        else:
            inserted = True
    if cand is None or cand.legal_entity_id != entity.id:
        return None, False  # ponytail: one entity per CNR; a second entity's hit is left to the first
    if name not in (cand.matched_aliases or []):
        cand.matched_aliases = [*(cand.matched_aliases or []), name]
    if cand.status != "pending":
        return None, False  # confirmed / rejected rows are never re-scored or re-opened
    _fill(cand, h)
    sc = identify.score(
        legal_name=entity.name, aliases=list(entity.aliases or []), matched_aliases=cand.matched_aliases,
        parties=cand.parties, case_type=cand.case_type, case_number=cand.case_number,
        filing_date=cand.filing_date, next_hearing_date=cand.next_hearing_date,
        decided=identify.is_decided(cand.case_status, cand.decision_date),
        history=rules["history"], thresholds=rules["thresholds"])
    cand.score, cand.identification = sc.score, sc.identification
    cand.evidence, cand.uncertainties, cand.missing = sc.evidence, sc.uncertainties, sc.missing
    cand.matched_party, cand.our_role = sc.matched_party, sc.our_role
    cand.similar_name = bool(sc.matched_party) and is_similar_name(
        [entity.name, *(entity.aliases or [])], sc.matched_party)
    return cand, inserted


def _queue_identification(db, cand: CourtCaseCandidate, *, retry_failed: bool) -> None:
    if not (cand.identification == "identified" or (cand.identification == "needs_review" and not cand.ai_explanation)):
        return
    job = create_job(
        db, org_id=cand.org_id, job_type="court_identification", resource_type="court_case_candidate",
        resource_id=cand.id, created_by_user_id=None,
        idempotency_key=f"court_identification:{cand.id}:{cand.identification}")
    if job.status == JobStatus.FAILED and not retry_failed:
        return  # a machine does not re-run a job that failed on a model call
    db.commit()
    dispatch_job(db, job=job)
    db.commit()


def _save(db, job: JobRun, meta: dict, done: int) -> None:
    meta["cost_inr"] = round(meta["searches"] * policy.PRICES[settings.ecourts_plan]["search"], 2)
    job.metadata_json = {**(job.metadata_json or {}), **meta}  # a new dict, or the JSON column misses the change
    job.progress = max(job.progress or 0, int(done / max(1, len(meta["names"])) * 95))
    db.commit()


def _end(db, job: JobRun, meta: dict, touched: dict, new_cnrs: list[str], failure: dict | None) -> None:
    for band in ("identified", "needs_review", "unlikely"):
        meta[band] = sum(1 for c in touched.values() if c.identification == band and c.status == "pending")
    _save(db, job, meta, len(meta["names"]))
    write_audit_log(
        db, action="court_discovery.finished", resource_type="legal_entity", resource_id=job.resource_id,
        org_id=job.org_id, actor_user_id=job.created_by_user_id,
        metadata={"job_id": job.id, "searches": meta["searches"], "results": meta["results"],
                  "distinct": meta["distinct"], "new_cnrs": new_cnrs, "identified": meta["identified"],
                  "needs_review": meta["needs_review"], "unlikely": meta["unlikely"]})
    job.finished_at = utcnow()
    if failure is None:
        job.status, job.progress, job.error_message = JobStatus.SUCCEEDED, 100, None
        job.metadata_json = {k: v for k, v in job.metadata_json.items() if k != "failure"}
    else:
        job.status, job.error_message = JobStatus.FAILED, failure["reason"]
        job.metadata_json = {**job.metadata_json, "failure": failure}
    db.commit()


def _stop_sentence(exc: Exception) -> str | None:
    """A provider problem that would fail every later name the same way -> its plain sentence."""
    if isinstance(exc, CourtSyncOff):
        return "Court data is switched off."
    if isinstance(exc, (ProviderBlocked, ec.AuthFailed)):
        return REFUSED
    if isinstance(exc, ec.OutOfCredits):
        return NO_CREDITS
    return None


def run_discovery_job(db, job: JobRun) -> None:
    """Sync. Marks its own job SUCCEEDED or FAILED; a provider error never escapes."""
    org_id, today = job.org_id, utcnow().date()
    entity = db.get(LegalEntity, job.resource_id)
    meta = {**_blank_totals(), **(job.metadata_json or {})}
    meta.pop("failure", None)
    if entity is None or entity.org_id != org_id:
        return _end(db, job, meta, {}, [], failure_from_exception(SetupError("This entity no longer exists.")))
    all_years = bool(meta.get("all_years"))
    rules = {"thresholds": identify.get_thresholds(db, org_id),
             "history": identify.entity_history(db, org_id, entity.id)}
    calls = CourtCalls(db, org_id, purpose="discovery", legal_entity_id=entity.id)
    touched: dict[str, CourtCaseCandidate] = {}
    new_cnrs: list[str] = []
    seen: set[str] = set()
    on_file: set[str] = set()
    failure: dict | None = None
    names = meta["names"]
    for done, row in enumerate(names):
        name, row_seen, page = row["name"], set(), 1
        query = ec.SearchQuery(
            litigants=[name], name_match_mode="phrase", newest_first=True,
            filed_from=None if all_years else today - timedelta(days=policy.DISCOVERY_LOOKBACK_DAYS),
            page_size=policy.DISCOVERY_PAGE_SIZE)
        while True:
            try:
                res = calls.search_page(query, page)
            except Exception as exc:  # the call wrote nothing to our session (the ledger has its own)
                row["state"] = "stopped"
                if isinstance(exc, ec.RateLimited):
                    row["note"] = "Stopped by the hourly limit."
                    failure = failure_from_exception(PlainError(
                        f"The hourly court-data limit was reached after {done} of {len(names)} names. "
                        "Search again in an hour."))
                elif (sentence := _stop_sentence(exc)) is not None:
                    row["note"] = sentence
                    failure = failure_from_exception(SetupError(sentence))
                elif isinstance(exc, ec.CourtProviderError):
                    row["state"] = "failed"
                    row["note"] = _CODE_SENTENCE.get(exc.code, "The court data service could not search this name.")
                else:
                    raise
                break
            fresh = {h.cnr for h in res.hits} - row_seen
            if page > 1 and res.hits and not fresh:
                row["state"], row["note"] = "stopped", SAME_RESULTS
                break
            row_seen |= fresh
            row["pages"], row["results"] = page, row["results"] + len(res.hits)
            meta["searches"] += 1
            meta["results"] += len(res.hits)
            batch = []
            file_now = _on_file(db, org_id, [h.cnr for h in res.hits])
            for h in res.hits:
                if h.cnr in file_now:
                    on_file.add(h.cnr)
                    seen.add(h.cnr)
                    continue
                cand, inserted = _merge(db, org_id, entity, name, h, rules)
                seen.add(h.cnr)
                if cand is not None:
                    touched[h.cnr] = cand
                    batch.append(cand)
                    if inserted:
                        new_cnrs.append(h.cnr)
            meta["distinct"], meta["already_on_file"] = len(seen), len(on_file)
            meta["new_cases"] = len(new_cnrs)
            _save(db, job, meta, done)
            for cand in batch:
                _queue_identification(db, cand, retry_failed=all_years)
            if not res.has_next:
                row["state"] = "done"
                break
            if page >= policy.DISCOVERY_PAGE_SAFETY:
                row["state"], row["note"] = "stopped", f"Stopped after {policy.DISCOVERY_PAGE_SAFETY} pages for this name."
                break
            page += 1
        _save(db, job, meta, done + 1)
        if failure is not None:
            break
    _end(db, job, meta, touched, new_cnrs, failure)


# ---- reading a run --------------------------------------------------------------------------------------


def run_view(job: JobRun) -> s.DiscoveryRun:
    m = job.metadata_json or {}
    return s.DiscoveryRun(
        id=job.id, legal_entity_id=job.resource_id, status=str(job.status), all_years=bool(m.get("all_years")),
        started_at=job.started_at or job.created_at, finished_at=job.finished_at,
        names=[s.DiscoveryNameResult(name=n["name"], pages=n.get("pages", 0), results=n.get("results", 0),
                                     state=n.get("state", "pending"), note=n.get("note")) for n in m.get("names", [])],
        searches=m.get("searches", 0), cost_inr=float(m.get("cost_inr", 0)), results=m.get("results", 0),
        distinct=m.get("distinct", 0), duplicates_merged=max(0, m.get("results", 0) - m.get("distinct", 0)),
        new_cases=m.get("new_cases", 0), already_on_file=m.get("already_on_file", 0),
        identified=m.get("identified", 0), needs_review=m.get("needs_review", 0), unlikely=m.get("unlikely", 0),
        failure_reason=(m.get("failure") or {}).get("reason"))
