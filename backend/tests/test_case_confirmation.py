"""Spec 018 A3.7 (T074): confirming a found court case opens exactly one case file.

Failure modes guarded: a second case file for one case (or a second paid fetch), a case-file
date invented from "today", a decided case getting a workflow and an owner, a model failure
routing a case with a guessed category, a rejected case coming back, and a redelivered job
doing the work twice. Runs on the mock provider inside one rolled-back transaction.
"""

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.database import new_uuid, utcnow
from app.core.enums import JobStatus
from app.core.models import AuditLog
from app.integrations import _ecourts_mock as m
from app.integrations.ecourts import ProviderDown
from app.jobs.models import JobRun
from app.notices import routing, workflow
from app.notices.checks import evaluate_checks
from app.notices.court import identification, identify
from app.notices.court.models import CourtCase, CourtCaseCandidate, CourtSyncRun
from app.notices.court.provider_calls import CourtCalls
from app.notices.models import Notice, NoticeCategory, NoticeEvent
from app.parties.models import LegalEntity

SAMPLE = "Sample Industries Limited"
PARTIES = [{"name": SAMPLE, "role": "petitioner"}, {"name": "Acme Traders Pvt Ltd", "role": "respondent"}]


@pytest.fixture
def env(db_session, monkeypatch):
    import app.models  # noqa: F401
    from app.auth.models import User

    user = db_session.query(User).filter(User.org_id.is_not(None)).first()
    if user is None:
        pytest.skip("no user in the test database")
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    monkeypatch.setattr(settings, "ecourts_rate_per_minute", 1000)
    monkeypatch.setattr(settings, "ecourts_rate_per_hour", 100000)
    ledger: list[str] = []
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: ledger.append(endpoint))
    routed: list[str] = []
    monkeypatch.setattr(routing, "route_notice", lambda db, n, actor_user_id: routed.append(n.id))
    pinned: list[str] = []
    monkeypatch.setattr(workflow, "attach", lambda db, n, actor_user_id=None: pinned.append(n.id))
    org = user.org_id
    entity = LegalEntity(org_id=org, name=SAMPLE, aliases=[], active=True)
    cat = NoticeCategory(org_id=org, key=f"k{new_uuid()[:8]}", name=f"Cat {new_uuid()[:8]}")
    db_session.add_all([entity, cat])
    db_session.flush()

    def cand(cnr=m.DISTRICT_CNR, **kw) -> CourtCaseCandidate:
        row = dict(org_id=org, purpose="discovery", legal_entity_id=entity.id, provider_case_id=cnr,
                   court_level="DC", court_name="District Court, Delhi", case_number="CS/1234/2024",
                   case_type="CS", filing_year=2024, parties=PARTIES, matched_party=SAMPLE,
                   matched_name=SAMPLE, matched_aliases=[SAMPLE], status="pending", score=0.95,
                   identification="identified", case_status="Pending", our_role="petitioner")
        c = CourtCaseCandidate(**{**row, **kw})
        db_session.add(c)
        db_session.flush()
        return c

    return SimpleNamespace(db=db_session, org=org, user=user, entity=entity, cat=cat, cand=cand,
                           ledger=ledger, routed=routed, pinned=pinned, monkeypatch=monkeypatch)


def _confirm(env, c, *, user=None, category=None):
    return identification.confirm(env.db, c.id, user=user, reason=None,
                                  category=category or (env.cat.id, "A civil suit.", "call-1"))


def _kinds(env, n):
    return [e.kind for e in env.db.scalars(select(NoticeEvent).where(NoticeEvent.notice_id == n.id))]


def test_auto_confirm_opens_one_case_file_with_one_fetch_and_no_invented_dates(env):
    c = env.cand()
    n = _confirm(env, c)
    assert env.ledger == ["case"]  # ONE case-detail fetch, none for a link sync
    assert not env.db.scalars(select(CourtSyncRun).where(CourtSyncRun.trigger == "link")).all()
    assert n.source == "discovery" and n.court_match_method == "auto_identified"
    assert n.court_linked_by_user_id is None and n.category_id == env.cat.id
    # source A (paper) stays empty: the court record never stands in for it
    assert n.received_on is None and n.notice_date is None and n.court_name is None and n.case_number is None
    assert n.raised_by == "us"  # we are the petitioner in the court record
    assert env.routed == [n.id] and env.pinned == [n.id]
    assert (c.status, c.decided_by, c.created_notice_id) == ("confirmed", "auto", n.id)
    assert {"registered", "category_set", "case_identified"} <= set(_kinds(env, n))
    assert env.db.scalar(select(AuditLog.id).where(
        AuditLog.action == "court_identification.confirmed", AuditLog.resource_id == c.id))


def test_the_case_court_level_reaches_the_routing_rule():
    rule = SimpleNamespace(active=True, sort_order=1, created_at=utcnow(), id="r", cond_category_id=None,
                           cond_legal_entity_id=None, cond_court_level="DC", cond_priority=None)
    n = SimpleNamespace(category_id=None, legal_entity_id=None, court_level=None, priority=None, reading=None)
    assert routing.select_rule([rule], n) is None
    assert routing.select_rule([rule], n, court_level="DC") is rule


def test_court_found_case_passes_entity_and_deadline_checks(env):
    n = _confirm(env, env.cand())
    results = {r["key"]: r["passed"] for r in evaluate_checks(env.db, n)}
    assert results["entity"] and results["deadline"] and results["category"]


def test_decided_case_is_history_with_no_call_no_pin_no_owner_and_a_stopped_case(env):
    c = env.cand(cnr="KACT010033342024", case_status="DISPOSED", decision_date=m.date(2021, 8, 12),
                 score=0.9)
    n = _confirm(env, c)
    assert env.ledger == []
    assert (n.status, n.closure_reason, n.review_state) == ("closed", "decided", "not_applicable")
    assert "2021-08-12" in n.closure_note
    assert n.owner_user_id is None and n.category_id is None and n.workflow_id is None
    assert env.routed == [] and env.pinned == []
    case = env.db.get(CourtCase, n.court_case_id)
    assert (case.check_frequency, case.stopped_reason, case.disposed_on) == (
        "stopped", "disposed", m.date(2021, 8, 12))
    assert "recorded_as_history" in _kinds(env, n)


def test_a_person_confirming_is_recorded_as_a_person(env):
    c = env.cand(identification="needs_review", score=0.6)
    n = identification.confirm(env.db, c.id, user=env.user, reason="Checked the CNR", category=(None, None, None))
    assert n.court_match_method == "confirmed_by_person" and n.court_linked_by_user_id == env.user.id
    assert (c.decided_by, c.decided_by_user_id, c.decision_reason) == ("person", env.user.id, "Checked the CNR")


def test_category_failure_needs_review_not_routed_with_a_history_sentence(env):
    n = _confirm(env, env.cand(), category=(None, "The AI service did not answer.", None))
    assert n.review_state == "needs_review" and "category" in n.failed_checks
    assert env.routed == []
    body = env.db.scalar(select(NoticeEvent.body).where(
        NoticeEvent.notice_id == n.id, NoticeEvent.kind == "category_not_set"))
    assert "did not answer" in body


def _redeliver(env, first):
    c = env.db.scalar(select(CourtCaseCandidate).where(CourtCaseCandidate.created_notice_id == first.id))
    c.status = "pending"  # a redelivery that races past the status check
    env.db.flush()
    return c


def test_a_case_that_already_has_a_case_file_gets_no_second_one_and_no_second_fetch(env):
    first = _confirm(env, env.cand())
    second = _confirm(env, _redeliver(env, first))
    assert second.id == first.id and env.ledger == ["case"]
    assert len(env.db.scalars(select(Notice).where(Notice.court_case_id == first.court_case_id)).all()) == 1


def test_unique_index_race_attaches_to_the_winner(env):
    first = _confirm(env, env.cand())
    c2 = _redeliver(env, first)
    real = identification.case_file_for
    misses = iter([None])  # the first lookup misses: the other worker had not committed yet
    env.monkeypatch.setattr(identification, "case_file_for", lambda *a: next(misses, None) or real(*a))
    assert _confirm(env, c2).id == first.id
    assert len(env.db.scalars(select(Notice).where(Notice.court_case_id == first.court_case_id)).all()) == 1


def test_reject_records_who_why_and_audit_and_a_second_reject_is_refused(env):
    c = env.cand(identification="needs_review", score=0.6)
    out = identification.reject(env.db, c.id, user=env.user, reason="Different Sample company")
    assert (out.status, out.decided_by, out.decision_reason) == ("rejected", "person", "Different Sample company")
    assert env.db.scalar(select(AuditLog.id).where(
        AuditLog.action == "court_identification.rejected", AuditLog.resource_id == c.id))
    assert identification.reject(env.db, c.id, user=env.user, reason=None) is None
    assert identification.confirm(env.db, c.id, user=None, reason=None, category=(None, None, None)) is None


def _job(env, c) -> JobRun:
    j = JobRun(org_id=env.org, job_type="court_identification", resource_type="court_case_candidate",
               resource_id=c.id, status=JobStatus.RUNNING, idempotency_key=f"t:{new_uuid()}")
    env.db.add(j)
    env.db.flush()
    return j


def test_job_confirms_an_identified_case_and_a_redelivery_is_a_no_op(env):
    seen = []

    def pick(db, cand, *, user_id, acts=None):
        seen.append(acts)
        return env.cat.id, "A civil suit.", "call-1"

    env.monkeypatch.setattr(identify, "pick_category_sync", pick)
    c = env.cand()
    j = _job(env, c)
    asyncio.run(identification.run_identification_job(env.db, j))
    assert j.status == JobStatus.SUCCEEDED and c.status == "confirmed"
    assert seen == [["Consumer Protection Act, 2019"]]  # the fetched case's acts reach the category agent
    j2 = _job(env, c)
    asyncio.run(identification.run_identification_job(env.db, j2))
    assert j2.status == JobStatus.SUCCEEDED and env.ledger == ["case"]
    assert len(env.db.scalars(select(Notice).where(Notice.id == c.created_notice_id)).all()) == 1


def test_provider_error_fails_the_job_and_leaves_the_candidate_pending(env):
    def pick(db, cand, *, user_id, acts=None):
        return env.cat.id, "x", None

    def down(self, cnr):
        raise ProviderDown("down")

    env.monkeypatch.setattr(identify, "pick_category_sync", pick)
    env.monkeypatch.setattr(CourtCalls, "get_case", down)
    env.monkeypatch.setattr(env.db, "rollback", lambda: None)  # the test's one transaction must survive
    c = env.cand()
    j = _job(env, c)
    asyncio.run(identification.run_identification_job(env.db, j))
    assert j.status == JobStatus.FAILED and j.metadata_json["failure"]["reason"]
    assert c.status == "pending" and c.created_notice_id is None


def test_job_explains_a_needs_review_case_once(env):
    seen = []

    async def explain(db, cand, *, job_id):
        seen.append(cand.id)
        cand.ai_leaning, cand.ai_explanation = "unsure", "The name adds words."

    env.monkeypatch.setattr(identify, "explain", explain)
    c = env.cand(identification="needs_review", score=0.6)
    for _ in range(2):
        asyncio.run(identification.run_identification_job(env.db, _job(env, c)))
    assert seen == [c.id] and c.status == "pending" and c.ai_explanation


def test_discovery_other_org_cannot_confirm(env):
    c = env.cand()
    other = SimpleNamespace(id="u", org_id="another-org", full_name="X")
    assert identification.confirm(env.db, c.id, user=other, reason=None, category=(None, None, None)) is None
