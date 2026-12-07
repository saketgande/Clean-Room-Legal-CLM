"""Court matching (spec 018, AC-041..048, AC-053, FR-048..FR-058).

Failure modes guarded: auto-linking a case when we are not certain (entity not a party,
two case numbers, a near-miss name), an unknown court becoming an error instead of Confirm
match, and a provider hiccup ending the match instead of retrying. Runs on the mock
provider inside one rolled-back transaction (commit swapped for flush); the ledger rows
are written on their own session and removed after.
"""

import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.database import utcnow
from app.integrations import _ecourts_mock as m
from app.integrations.ecourts import ProviderDown
from app.notices.court import matching, policy
from app.notices.court.models import CourtCase, CourtCaseCandidate, CourtCaseOrder
from app.notices.court.provider_calls import CourtCalls
from app.notices.models import Notice
from app.parties.models import LegalEntity

SAMPLE = "Sample Industries Limited"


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
    # The ledger commits on its own session, which cannot see this test's uncommitted notice
    # (FK); its behaviour is pinned in test_court_provider_calls.py.
    ledger = []
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: ledger.append(endpoint))
    org = user.org_id
    entity = LegalEntity(org_id=org, name=SAMPLE, aliases=[], active=True)
    db_session.add(entity)
    db_session.flush()
    return SimpleNamespace(db=db_session, org=org, user=user, entity=entity, monkeypatch=monkeypatch,
                           ledger=ledger)


def _notice(env, **kw) -> Notice:
    kw.setdefault("legal_entity_id", env.entity.id)
    n = Notice(org_id=env.org, direction="received", source="upload", review_state="matching",
               court_match_state="queued", court_match_queued_at=utcnow(), owner_user_id=env.user.id, **kw)
    env.db.add(n)
    env.db.flush()
    return n


def _run(env, n) -> str:
    return matching.run_match(env.db, CourtCalls(env.db, env.org, purpose="match", notice_id=n.id), n)


def _cands(env, n):
    return env.db.scalars(select(CourtCaseCandidate).where(CourtCaseCandidate.notice_id == n.id)).all()


def test_cnr_with_our_entity_as_party_links_verified_with_baseline(env):
    n = _notice(env, printed_cnr=m.HIGH_COURT_CNR)
    assert _run(env, n) == "linked"
    assert n.court_match_method == "cnr_verified" and n.court_case_id
    case = env.db.get(CourtCase, n.court_case_id)
    assert case.provider_case_id == m.HIGH_COURT_CNR and case.sync_state == "ok"
    order = env.db.scalar(select(CourtCaseOrder).where(CourtCaseOrder.court_case_id == case.id))
    assert order.baseline and order.text_state == "skipped"  # existing orders: no fetch, no alert
    assert n.review_state in ("passed", "needs_review")  # settled, no longer 'matching'


def test_cnr_where_we_are_not_a_party_goes_to_confirm_with_the_case_as_candidate(env):
    other = LegalEntity(org_id=env.org, name="Unrelated Holdings Ltd", aliases=[], active=True)
    env.db.add(other)
    env.db.flush()
    n = _notice(env, printed_cnr=m.DISTRICT_CNR, legal_entity_id=other.id)
    assert _run(env, n) == "needs_confirmation"
    assert n.court_case_id is None
    assert [c.provider_case_id for c in _cands(env, n)] == [m.DISTRICT_CNR]


def test_tribunal_cnr_from_the_provider_links(env):
    n = _notice(env, printed_cnr=m.TRIBUNAL_CNR)
    assert _run(env, n) == "linked"
    assert env.db.get(CourtCase, n.court_case_id).is_official_cnr is False


class _OnboardingProvider(m.MockCourtProvider):
    """Holds nothing until refreshed, like the vendor onboarding a CNR."""

    def __init__(self):
        super().__init__()
        self._hidden = {m.HIGH_COURT_CNR}

    def get_case(self, cnr):
        if cnr in self._hidden:
            from app.integrations.ecourts import CaseNotFound
            raise CaseNotFound("not held")
        return super().get_case(cnr)

    def refresh(self, cnr):
        self._hidden.discard(cnr)

    def bulk_refresh_status(self, cnrs):
        return {c: "done" for c in cnrs}


def test_unheld_cnr_is_refreshed_then_found_on_the_next_pass(env):
    prov = _OnboardingProvider()
    prov._hidden = {m.HIGH_COURT_CNR}
    env.monkeypatch.setattr("app.notices.court.provider_calls.get_court_provider", lambda: prov)
    n = _notice(env, printed_cnr=m.HIGH_COURT_CNR)
    assert _run(env, n) == "waiting_refresh"
    assert n.court_case_id is None
    assert _run(env, n) == "linked" and n.court_match_method == "cnr_verified"


def test_cnr_the_provider_never_holds_goes_to_confirm_with_a_plain_reason(env):
    n = _notice(env, printed_cnr=m.UNKNOWN_CNR)
    assert _run(env, n) == "needs_confirmation"
    assert n.court_match_reason == "The court data provider does not hold this case."


def test_waiting_refresh_that_runs_out_of_time_asks_a_person(env):
    class Stuck(_OnboardingProvider):
        def bulk_refresh_status(self, cnrs):
            return {c: "pending" for c in cnrs}

    env.monkeypatch.setattr("app.notices.court.provider_calls.get_court_provider", lambda: Stuck())
    n = _notice(env, printed_cnr=m.HIGH_COURT_CNR)
    assert _run(env, n) == "waiting_refresh"
    assert _run(env, n) == "waiting_refresh"  # still inside the wait
    n.court_match_queued_at = utcnow() - timedelta(minutes=policy.REFRESH_WAIT_MINUTES + 1)
    assert _run(env, n) == "needs_confirmation"


def test_case_number_with_one_result_naming_our_entity_links(env):
    n = _notice(env, case_number="WP(C)/5567/2023", court_name="High Court of Delhi", court_level="HC")
    assert _run(env, n) == "linked" and n.court_match_method == "case_number_match"


def test_case_number_with_two_results_goes_to_confirm_with_both(env):
    dup = m.MockCourtProvider()
    twin = dup._cases[m.DISTRICT_CNR].model_copy(update={"cnr": "DLCT010077772024"})
    dup._cases[twin.cnr] = twin
    env.monkeypatch.setattr("app.notices.court.provider_calls.get_court_provider", lambda: dup)
    n = _notice(env, case_number="CS/1234/2024", court_name="District Court, Delhi", court_level="DC")
    assert _run(env, n) == "needs_confirmation"
    assert n.court_case_id is None and len(_cands(env, n)) == 2


def test_unrecognised_court_is_confirm_match_not_an_error(env):
    n = _notice(env, case_number="CS/1234/2024", court_name="Court Of Nowhere", court_level="DC")
    assert _run(env, n) == "needs_confirmation"
    assert "not recognised" in n.court_match_reason


def test_case_number_without_a_court_is_never_auto_linked(env):
    n = _notice(env, case_number="CS/1234/2024")
    assert _run(env, n) == "needs_confirmation"


def test_party_names_with_one_exact_case_link_as_single_name_match(env):
    n = _notice(env, counterparty_name="Bolt Logistics", court_level="DC", case_year=2024)
    env.monkeypatch.setattr(m.MockCourtProvider, "search", _only({m.NEW_ORDER_CNR}), raising=True)
    assert _run(env, n) == "linked" and n.court_match_method == "single_name_match"


def _only(cnrs):
    orig = m.MockCourtProvider.search

    def search(self, q):
        return [h for h in orig(self, q) if h.cnr in cnrs]

    return search


def test_party_names_with_no_result_list_nothing_and_link_nothing(env):
    n = _notice(env, counterparty_name="Nobody", court_level="HC", case_year=2024)
    env.monkeypatch.setattr(m.MockCourtProvider, "search", _only(set()), raising=True)
    assert _run(env, n) == "needs_confirmation"
    assert n.court_case_id is None and not _cands(env, n)


def test_party_names_with_several_results_list_candidates(env):
    ent = LegalEntity(org_id=env.org, name="Acme Traders", aliases=["Acme Traders Pvt Ltd"], active=True)
    env.db.add(ent)
    env.db.flush()
    n = _notice(env, legal_entity_id=ent.id, court_level="DC", case_year=2024)
    assert _run(env, n) == "needs_confirmation"
    assert n.court_case_id is None and len(_cands(env, n)) == 3


def test_a_near_miss_name_is_never_auto_linked(env):
    ent = LegalEntity(org_id=env.org, name=m.SIMILAR_NAME, aliases=[], active=True)
    env.db.add(ent)
    env.db.flush()
    n = _notice(env, legal_entity_id=ent.id, court_level="DC", case_year=2024)
    assert _run(env, n) == "needs_confirmation"
    cands = _cands(env, n)
    assert n.court_case_id is None and len(cands) == 1 and cands[0].similar_name


def test_alias_is_searched_and_counts_as_our_name(env):
    env.entity.aliases = ["Zenith Corporation Pvt Ltd"]
    n = _notice(env, court_level="DC", case_year=2024, counterparty_name="Fourth Co")
    env.monkeypatch.setattr(m.MockCourtProvider, "search", _only({"KACT010033342024"}), raising=True)
    seen = []
    orig = m.MockCourtProvider.search
    env.monkeypatch.setattr(m.MockCourtProvider, "search",
                            lambda self, q: seen.append(q.litigants[0]) or orig(self, q))
    env.entity.name = "Zenith Corp"
    assert _run(env, n) == "linked"
    assert seen == ["Zenith Corp", "Zenith Corporation Pvt Ltd"]  # one search per name, then the alias hit


def test_filing_year_is_narrowed_to_plus_minus_one(env):
    n = _notice(env, counterparty_name="Bolt Logistics", court_level="DC", case_year=2030)
    assert _run(env, n) == "needs_confirmation" and not _cands(env, n)


def test_two_notices_share_one_case_row(env):
    a, b = _notice(env, printed_cnr=m.HIGH_COURT_CNR), _notice(env, printed_cnr=m.HIGH_COURT_CNR)
    assert _run(env, a) == "linked" and _run(env, b) == "linked"
    assert a.court_case_id == b.court_case_id


def test_supreme_court_with_the_flag_off_is_unavailable_and_makes_no_call(env):
    env.monkeypatch.setattr(settings, "ecourts_supreme_court_matching", False)
    n = _notice(env, court_level="SC", printed_cnr="SCIN010000012024")
    assert _run(env, n) == "unavailable"
    assert env.ledger == []


def test_provider_error_keeps_the_notice_queued_for_the_next_tick(env):
    class Down(m.MockCourtProvider):
        def get_case(self, cnr):
            raise ProviderDown("503")

    env.monkeypatch.setattr("app.notices.court.provider_calls.get_court_provider", lambda: Down())
    n = _notice(env, printed_cnr=m.HIGH_COURT_CNR)
    assert _run(env, n) == "queued" and n.court_match_attempts == 1
    n.court_match_queued_at = utcnow() - timedelta(minutes=policy.REFRESH_WAIT_MINUTES + 1)
    assert _run(env, n) == "needs_confirmation"


def test_gate_closed_during_the_run_is_unavailable(env):
    env.monkeypatch.setattr(settings, "court_sync_enabled", False)
    n = _notice(env, printed_cnr=m.HIGH_COURT_CNR)
    assert _run(env, n) == "unavailable"


def test_process_pending_matches_settles_queued_notices_and_respects_the_deadline(env):
    n = _notice(env, printed_cnr=m.HIGH_COURT_CNR)
    assert matching.process_pending_matches(env.db, env.org, until=time.monotonic() - 1) == 0
    assert n.court_match_state == "queued"
    assert matching.process_pending_matches(env.db, env.org, until=time.monotonic() + 60) >= 1
    assert n.court_match_state == "linked"
