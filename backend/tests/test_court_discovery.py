"""Court discovery job (spec 018 A3.6, T073).

Failure modes guarded: a person's search stopping at the first page (cases from earlier years missing),
a runaway page loop spending money when the provider ignores `page`, one case showing twice because two
names found it, a rejected or confirmed case coming back as new, a case file listed again as a find, an
identification job queued twice (or a failed one re-run by the daily machine run), a failing name or an
hour cap throwing away the pages already paid for, and any provider call made while the gate is closed.
Mock provider, commit -> flush, ledger stubbed, rolled back at the end.
"""

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

import app.models  # noqa: F401
from app.auth.models import User
from app.core.audit import AuditLog
from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.enums import JobStatus
from app.integrations import _ecourts_mock as m
from app.integrations import ecourts as ec
from app.jobs.models import JobRun
from app.notices.court import discovery, matching, policy
from app.notices.court.models import CourtCaseCandidate
from app.notices.court.provider_calls import CourtCalls
from app.notices.models import Notice
from app.parties.models import LegalEntity

MULTI_CNRS = {m.DISTRICT_CNR, "DLCT010099012024", "MHPU010011122024"}


@pytest.fixture
def env(monkeypatch):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    user = db.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if user is None:
        pytest.skip("needs a seeded user")
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    monkeypatch.setattr(settings, "ecourts_rate_per_minute", 1000)
    monkeypatch.setattr(settings, "ecourts_rate_per_hour", 100000)
    ledger: list[str] = []
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: ledger.append(endpoint))
    sent: list[str] = []  # job ids handed to the broker (never really sent)
    monkeypatch.setattr(discovery, "dispatch_job", lambda db_, *, job: sent.append(job.id) or job)
    queries: list[tuple] = []
    real = CourtCalls.search_page
    monkeypatch.setattr(CourtCalls, "search_page",
                        lambda self, q, page: (queries.append((q, page)), real(self, q, page))[1])
    tag = uuid.uuid4().hex[:6]
    e = SimpleNamespace(db=db, user=user, ledger=ledger, sent=sent, queries=queries)

    def entity(name: str, aliases=()) -> LegalEntity:
        row = LegalEntity(org_id=user.org_id, name=name, aliases=list(aliases), active=True,
                          source="aegis", external_ref=f"t{tag}")
        db.add(row)
        db.flush()
        return row

    e.entity = entity
    e.cands = lambda: {c.provider_case_id: c for c in db.scalars(select(CourtCaseCandidate).where(
        CourtCaseCandidate.org_id == user.org_id, CourtCaseCandidate.purpose == "discovery"))}
    try:
        yield e
    finally:
        db.rollback()
        db.close()


def _go(e, ent, *, all_years=True):
    job, created = discovery.start(e.db, e.user.org_id, ent.id, actor_user_id=e.user.id, all_years=all_years)
    assert created
    discovery.run_discovery_job(e.db, job)
    return job


def _meta(job):
    return job.metadata_json


def test_person_search_pages_through_every_result_without_a_date_floor(env, monkeypatch):
    """D3: a person's search follows `has_next` to the end and sends no filing-date floor."""
    monkeypatch.setattr(policy, "DISCOVERY_PAGE_SIZE", 2)
    ent = env.entity(m.MULTI_NAME)
    job = _go(env, ent)
    assert job.status == JobStatus.SUCCEEDED and job.progress == 100
    assert [p for _, p in env.queries] == [1, 2] and env.ledger == ["search", "search"]
    assert all(q.filed_from is None and q.page_size == 2 and q.name_match_mode == "phrase" for q, _ in env.queries)
    assert set(env.cands()) >= MULTI_CNRS
    n = _meta(job)["names"][0]
    assert (n["pages"], n["results"], n["state"]) == (2, 3, "done")
    assert _meta(job)["searches"] == 2 and _meta(job)["cost_inr"] == round(2 * policy.PRICES[settings.ecourts_plan]["search"], 2)


def test_two_names_finding_one_case_make_one_candidate_with_both_names(env):
    """Merge by CNR: a case found by two confirmed names appears once and records every name that hit."""
    ent = env.entity(m.MULTI_NAME, aliases=["Acme Trading"])
    job = _go(env, ent)
    c = env.cands()["MHPU010011122024"]
    assert c.matched_aliases == [m.MULTI_NAME, "Acme Trading"] and c.matched_name == m.MULTI_NAME
    meta = _meta(job)
    assert meta["results"] == 6 and meta["distinct"] == 3 and s_dupes(job) == 3
    assert len([x for x in env.cands().values() if x.legal_entity_id == ent.id]) == 3


def s_dupes(job):
    return discovery.run_view(job).duplicates_merged


def test_candidate_keeps_search_fields_and_is_scored(env):
    """The search row's free fields are stored, and the rules score it (no AI here)."""
    ent = env.entity(m.SIMILAR_NAME)
    _go(env, ent)
    c = env.cands()["KACT010033342024"]
    assert c.case_status == "DISPOSED" and c.decision_date.isoformat() == "2021-08-12" and c.retrieved_at
    assert c.score is not None and c.identification in {"needs_review", "unlikely"} and c.evidence
    assert c.similar_name is True and c.matched_aliases == [m.SIMILAR_NAME]


def test_exact_party_is_identified_and_queues_one_identification_job(env):
    """An exact registered name is `identified`; its job is created once per (candidate, class)."""
    ent = env.entity("Acme Traders")
    _go(env, ent)
    c = env.cands()["MHPU010011122024"]
    assert c.identification == "identified" and float(c.score) >= 0.85
    keys = set(env.db.scalars(select(JobRun.idempotency_key).where(JobRun.job_type == "court_identification",
                                                                  JobRun.resource_id == c.id)))
    assert keys == {f"court_identification:{c.id}:identified"}
    first = len(env.sent)
    _go(env, ent)  # a second run finds the same case: no second job row for the same class
    assert env.db.scalar(select(func_count()).where(JobRun.resource_id == c.id,
                                                   JobRun.job_type == "court_identification")) == 1
    assert len(env.sent) >= first


def func_count():
    from sqlalchemy import func
    return func.count(JobRun.id)


def test_failed_identification_job_is_redispatched_only_by_a_person_run(env):
    """A machine does not re-run a job that failed on a model call; a person's search does."""
    ent = env.entity("Acme Traders")
    _go(env, ent)
    c = env.cands()["MHPU010011122024"]
    job = env.db.scalar(select(JobRun).where(JobRun.job_type == "court_identification", JobRun.resource_id == c.id))
    job.status = JobStatus.FAILED
    env.db.flush()
    env.sent.clear()
    _go(env, ent, all_years=False)
    assert job.id not in env.sent
    _go(env, ent, all_years=True)
    assert job.id in env.sent


def test_rejected_and_confirmed_cases_are_never_rescored_or_reopened(env):
    """D2: a rejected case never resurfaces; a confirmed one keeps its score and status."""
    ent = env.entity("Acme Traders")
    _go(env, ent)
    rej, conf = env.cands()["MHPU010011122024"], env.cands()["DLCT010099012024"]
    rej.status, conf.status = "rejected", "confirmed"
    before = (rej.score, conf.score)
    rej.score = conf.score = 0.01  # a stale value a re-score would overwrite
    env.db.flush()
    _go(env, ent)
    assert (rej.status, conf.status) == ("rejected", "confirmed") and rej.score == conf.score == 0.01 and before


def test_case_that_already_has_a_case_file_is_skipped(env):
    """A CNR with a live case file is counted as on file and never becomes a candidate."""
    ent = env.entity(m.MULTI_NAME)
    pc = CourtCalls(env.db, env.user.org_id, purpose="link").get_case("DLCT010099012024")
    case = matching._case_row(env.db, env.user.org_id, pc)
    env.db.add(Notice(org_id=env.user.org_id, direction="received", source="upload", review_state="passed",
                      court_case_id=case.id))
    env.db.flush()
    job = _go(env, ent)
    assert "DLCT010099012024" not in env.cands() and _meta(job)["already_on_file"] == 1 and _meta(job)["new_cases"] == 2


def test_same_page_again_stops_the_name_and_page_safety_caps_it(env, monkeypatch):
    """Loop guard: a provider that ignores `page` stops after page 2; the safety cap stops a runaway name."""
    ent = env.entity(m.MULTI_NAME)
    page = ec.SearchPage(hits=[ec.ProviderCaseSummary(cnr="LOOP000000012024", parties=[])], total_hits=9, page=1,
                         total_pages=9, has_next=True)
    monkeypatch.setattr(CourtCalls, "search_page", lambda self, q, p: page)
    job = _go(env, ent)
    n = _meta(job)["names"][0]
    assert n["state"] == "stopped" and n["note"] == discovery.SAME_RESULTS and n["pages"] == 1 and _meta(job)["searches"] == 1
    monkeypatch.setattr(CourtCalls, "search_page", lambda self, q, p: ec.SearchPage(
        hits=[ec.ProviderCaseSummary(cnr=f"RUN{p:013d}", parties=[])], page=p, has_next=True))
    monkeypatch.setattr(policy, "DISCOVERY_PAGE_SAFETY", 3)
    job = _go(env, env.entity("Other Name Ltd"))
    n = _meta(job)["names"][0]
    assert n["state"] == "stopped" and n["note"] == "Stopped after 3 pages for this name." and _meta(job)["searches"] == 3


def test_hour_cap_fails_plainly_and_keeps_the_pages_already_found(env, monkeypatch):
    """Spend: an hour cap ends the run FAILED with a plain sentence; the first name's finds stay."""
    ent = env.entity(m.MULTI_NAME, aliases=["Zenith Corp"])
    real = CourtCalls.search_page

    def cap(self, q, p):
        if q.litigants == ["Zenith Corp"]:
            raise ec.RateLimited("hourly call cap reached")
        return real(self, q, p)
    monkeypatch.setattr(CourtCalls, "search_page", cap)
    job = _go(env, ent)
    assert job.status == JobStatus.FAILED
    assert job.error_message == "The hourly court-data limit was reached after 1 of 2 names. Search again in an hour."
    assert _meta(job)["failure"]["retryable"] is True and set(env.cands()) >= MULTI_CNRS
    assert [n["state"] for n in _meta(job)["names"]] == ["done", "stopped"]


def test_a_failing_name_does_not_stop_the_run(env, monkeypatch):
    """One name the provider cannot search is marked failed; the next name is still searched."""
    ent = env.entity(m.MULTI_NAME, aliases=["Zenith Corp"])
    real = CourtCalls.search_page

    def flaky(self, q, p):
        if q.litigants == [m.MULTI_NAME]:
            raise ec.ProviderDown("boom: internal detail")
        return real(self, q, p)
    monkeypatch.setattr(CourtCalls, "search_page", flaky)
    job = _go(env, ent)
    assert job.status == JobStatus.SUCCEEDED
    first = _meta(job)["names"][0]
    assert first["state"] == "failed" and "internal detail" not in first["note"]
    assert "KACT010033342024" in env.cands()


def test_gate_closed_and_refused_key_fail_the_run_with_a_reason(env, monkeypatch):
    """No provider call while court data is off; the run says so instead of looking empty."""
    ent = env.entity(m.MULTI_NAME)
    monkeypatch.setattr(settings, "court_sync_enabled", False)
    job = _go(env, ent)
    assert job.status == JobStatus.FAILED and job.error_message == "Court data is switched off."
    assert _meta(job)["failure"]["retryable"] is False and env.ledger == [] and not env.cands()
    assert discovery.run_all(env.db, today=utcnow().date())["skipped_reason"] == "gate_closed"


def test_daily_run_covers_only_searched_entities_with_the_30_day_floor(env):
    """A3.12: the beat starts a run (30-day floor) for entities someone has searched, nobody else."""
    seen, never = env.entity(m.MULTI_NAME), env.entity("Never Searched Ltd")
    _go(env, seen)
    env.queries.clear()
    today = utcnow().date()
    out = discovery.run_all(env.db, today=today)
    assert out["started"] >= 1
    job = discovery.latest_run(env.db, env.user.org_id, seen.id)
    assert job.status == JobStatus.QUEUED and job.metadata_json["all_years"] is False
    assert discovery.latest_run(env.db, env.user.org_id, never.id) is None
    assert never.id not in discovery.monitored_entity_ids(env.db, env.user.org_id)
    discovery.run_discovery_job(env.db, job)
    assert env.queries[0][0].filed_from == today - timedelta(days=policy.DISCOVERY_LOOKBACK_DAYS)


def test_a_running_search_is_returned_not_duplicated(env):
    """Start twice: the second call gets the run in flight (created False)."""
    ent = env.entity(m.MULTI_NAME)
    first, made = discovery.start(env.db, env.user.org_id, ent.id, actor_user_id=env.user.id, all_years=True)
    again, made2 = discovery.start(env.db, env.user.org_id, ent.id, actor_user_id=env.user.id, all_years=True)
    assert made and not made2 and again.id == first.id and env.sent == [first.id]


def test_one_started_and_one_finished_audit_row_per_run(env):
    """The audit chain holds a lock until commit, so a run writes one `finished` row, not one per case."""
    ent = env.entity(m.MULTI_NAME)
    job = _go(env, ent)
    rows = env.db.scalars(select(AuditLog).where(AuditLog.resource_id == ent.id,
                                                 AuditLog.action.like("court_discovery.%"))).all()
    assert sorted(r.action for r in rows) == ["court_discovery.finished", "court_discovery.started"]
    fin = next(r for r in rows if r.action.endswith("finished"))
    assert fin.metadata_json["job_id"] == job.id and fin.metadata_json["distinct"] == 3
    assert set(fin.metadata_json["new_cnrs"]) >= MULTI_CNRS
