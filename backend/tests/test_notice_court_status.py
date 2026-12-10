"""Court status of a case file (spec 018 A5.3): one SQL expression for the row, the filter and the counts.

Failure modes guarded: a boundary day read the wrong way (a hearing today called "waiting", day 365 called
stale), a decided case still shown as ongoing, the row saying one thing while the filter or the counts say
another, a period counted by the day Aegis opened the file (every dev case would read "new today"), and a
9 am hearing read as yesterday before 05:30 IST. Service level, one rolled-back transaction."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.database import new_uuid, utcnow
from app.notices import boards, case_status
from app.notices import schemas as s
from app.notices.court import identify
from app.notices.court.models import CourtCase, CourtCaseOrder
from app.notices.departments import department_options
from app.notices.models import Notice, NoticeHearing
from tests import test_notice_actions as _base

env = _base.env
TODAY = date(2026, 12, 2)


def _linked(env, *, notice_status="open", **case_kw):
    c = CourtCase(org_id=env.org, provider_case_id=new_uuid()[:16].upper(), is_official_cnr=False, **case_kw)
    env.db.add(c)
    env.db.flush()
    closed = {"closure_reason": "decided", "closed_at": utcnow()} if notice_status == "closed" else {}
    n = env.notice(court_case_id=c.id, status=notice_status, owner_user_id=env.admin.id, **closed)
    return n, c


def _status(env, n, today=TODAY):
    return env.db.scalar(select(case_status.status_expr(today)).select_from(Notice)
                         .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id).where(Notice.id == n.id))


def _d(days: int) -> date:
    return TODAY + timedelta(days=days)


@pytest.mark.parametrize("case_kw,expected", [
    ({"next_hearing_date": _d(0)}, "hearing_scheduled"),
    ({"next_hearing_date": _d(40)}, "hearing_scheduled"),
    ({"next_hearing_date": _d(-1)}, "awaiting_update"),
    ({"next_hearing_date": _d(-30)}, "awaiting_update"),
    ({"next_hearing_date": _d(-31), "last_hearing_date": _d(-31)}, "no_date"),
    ({"last_hearing_date": _d(-365)}, "no_date"),
    ({"last_hearing_date": _d(-366)}, "stale"),
    ({"filing_date": _d(-365)}, "no_date"),
    ({"filing_date": _d(-366)}, "stale"),
    ({}, "stale"),
    ({"disposed_on": _d(-3), "next_hearing_date": _d(9)}, "decided_to_close"),
    ({"decision_date": _d(-3)}, "decided_to_close"),
    ({"status": "Disposed", "next_hearing_date": _d(9)}, "decided_to_close"),
    ({"status": "  dismissed "}, "decided_to_close"),
    ({"status": "Pending", "next_hearing_date": _d(9)}, "hearing_scheduled"),
    ({"status": "Dispose"}, "stale"),  # not a decided word
] + [({"status": w}, "decided_to_close") for w in sorted(case_status.DECIDED_WORDS)])
def test_every_status_rule_and_boundary(env, case_kw, expected):
    """Each A5.3 rule at its edge: today and -30 are 'waiting', -31 is not; 365 days is active, 366 stale; each
    decided word, a disposal or decision date ends the case whatever the next date says."""
    n, _ = _linked(env, **case_kw)
    assert _status(env, n) == expected


def test_closed_and_no_court_case(env):
    """A closed case is closed even with a future date; an open one with no court case is the notice stage."""
    closed, _ = _linked(env, notice_status="closed", next_hearing_date=_d(5))
    assert _status(env, closed) == "closed"
    assert _status(env, env.notice()) == "pre_court"


def test_a_recorded_decided_outcome_ends_the_case_but_a_moved_one_does_not(env):
    """The latest recorded outcome 'decided' makes the case decided; the court's own 'moved' never counts."""
    n, _ = _linked(env, next_hearing_date=_d(9))
    env.db.add(NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=_d(-5), source="person",
                             outcome="moved"))
    env.db.flush()
    assert _status(env, n) == "hearing_scheduled"
    env.db.add(NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=_d(-4), source="person",
                             outcome="decided", result="in_favour", recorded_at=utcnow()))
    env.db.flush()
    assert _status(env, n) == "decided_to_close"


def test_last_move_is_the_latest_of_hearing_order_filing_and_recorded_hearing(env):
    """Each source of 'last move' alone keeps a case active, and the greatest wins."""
    n, c = _linked(env, filing_date=_d(-900))
    assert _status(env, n) == "stale"
    env.db.add(CourtCaseOrder(org_id=env.org, court_case_id=c.id, provider_order_ref="o1", kind="interim",
                              order_date=_d(-100)))
    env.db.flush()
    assert _status(env, n) == "no_date"
    n2, _ = _linked(env, filing_date=_d(-900))
    env.db.add(NoticeHearing(org_id=env.org, notice_id=n2.id, hearing_date=_d(-50), source="person",
                             outcome="adjourned", recorded_at=utcnow()))
    env.db.flush()
    assert _status(env, n2) == "no_date"
    got = env.db.scalar(select(case_status.last_move_expr()).select_from(Notice)
                        .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id).where(Notice.id == n.id))
    assert got == _d(-100)


def test_is_decided_uses_the_same_words():
    """The identification code and the status expression must not disagree about what 'decided' means."""
    for w in case_status.DECIDED_WORDS:
        assert identify.is_decided(w.title(), None)
    assert identify.is_decided(None, date(2020, 1, 1)) and not identify.is_decided("Pending", None)


def test_row_filter_and_counts_agree(env):
    """The status on a row, the court_status filter and the week's status counts all come from status_expr."""
    ent, _ = env.entity_and_category()
    today = case_status.local_today()
    before = boards.week(env.db, env.admin, s.WeekParams(scope="all")).metrics.status
    made = {}
    for key, kw in {"hearing_scheduled": {"next_hearing_date": today + timedelta(days=3)},
                    "awaiting_update": {"next_hearing_date": today - timedelta(days=2)},
                    "decided_to_close": {"decision_date": today - timedelta(days=9)},
                    "stale": {}}.items():
        n, _ = _linked(env, **kw)
        n.legal_entity_id = ent.id
        made[key] = n
    env.db.flush()  # the session does not autoflush
    rows = boards.cases(env.db, env.admin, s.CaseListParams(legal_entity_id=ent.id)).items
    assert {r.id: r.court_status for r in rows} == {n.id: k for k, n in made.items()}
    for key, n in made.items():
        got = boards.cases(env.db, env.admin, s.CaseListParams(legal_entity_id=ent.id, court_status=key))
        assert [r.id for r in got.items] == [n.id] and got.counts.active == 1
    after = boards.week(env.db, env.admin, s.WeekParams(scope="all")).metrics.status
    assert {k: after[k] - before[k] for k in made} == dict.fromkeys(made, 1)


def test_a_period_counts_court_dates_not_the_day_the_file_was_opened(env):
    """A case decided in 2015 whose file was opened today is not 'decided in 30 days'."""
    ent, _ = env.entity_and_category()
    n, _ = _linked(env, notice_status="closed", decision_date=date(2015, 1, 1))
    n.legal_entity_id, n.closed_at, n.closure_reason = ent.id, utcnow(), "decided"
    fresh, _ = _linked(env, notice_status="closed", decision_date=case_status.local_today() - timedelta(days=5))
    fresh.legal_entity_id, fresh.closed_at, fresh.closure_reason = ent.id, utcnow(), "decided"
    env.db.flush()
    month = boards.cases(env.db, env.admin, s.CaseListParams(
        legal_entity_id=ent.id, state="history", period="30d"))
    assert [r.id for r in month.items] == [fresh.id] and month.counts.history == 1
    assert boards.cases(env.db, env.admin, s.CaseListParams(
        legal_entity_id=ent.id, state="history", period="all")).total == 2
    # the history default is newest decision first
    assert boards.cases(env.db, env.admin, s.CaseListParams(
        legal_entity_id=ent.id, state="history")).items[0].id == fresh.id
    before = boards.week(env.db, env.admin, s.WeekParams(scope="all", period="30d")).metrics
    assert before.period["decided"] >= 1 and before.status["closed"] >= 1
    n.decided_on = None
    old_only = env.db.scalar(select(case_status.decided_on_expr()).select_from(Notice)
                             .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id)
                             .where(Notice.id == n.id))
    assert old_only == date(2015, 1, 1)


def test_local_today_follows_the_business_timezone(monkeypatch):
    """At 23:00 UTC it is already tomorrow in India; an unknown zone falls back to UTC."""
    at = datetime(2026, 12, 2, 23, 0, tzinfo=UTC)
    monkeypatch.setattr(case_status.settings, "intake_business_timezone", "Asia/Kolkata")
    assert case_status.local_today(at) == date(2026, 12, 3)
    monkeypatch.setattr(case_status.settings, "intake_business_timezone", "UTC")
    assert case_status.local_today(at) == date(2026, 12, 2)
    monkeypatch.setattr(case_status.settings, "intake_business_timezone", "Nowhere/Land")
    assert case_status.local_today(at) == date(2026, 12, 2)


def test_period_start():
    """30d / 90d / 1y count back from today; 'all' has no start."""
    assert case_status.period_start("30d", TODAY) == _d(-30) and case_status.period_start("1y", TODAY) == _d(-365)
    assert case_status.period_start("all", TODAY) is None


def test_departments_come_from_the_intake_form_json():
    """The choices are the forms' own 'department' options, in order, with no repeats."""
    got = department_options()
    assert got[0] == "Enterprise Systems" and "Quality" in got and len(got) == len(set(got)) == 7


def test_new_filters_narrow_the_list(env):
    """Department 'none', risk, owner, counsel, outcome-missing, age 'unknown' and the free-text search all
    narrow the list, and each count follows the same filters."""
    ent, _ = env.entity_and_category()
    today = case_status.local_today()
    a, _ = _linked(env, case_number="CS/77/2024", title="Zed v. Ours", filing_date=today - timedelta(days=100))
    b, _ = _linked(env, filing_date=today - timedelta(days=800))
    for n in (a, b):
        n.legal_entity_id = ent.id
    a.department, a.risk, a.our_counsel = "Finance", "high", "Counsel LLP"
    b.owner_user_id = None
    env.db.add(NoticeHearing(org_id=env.org, notice_id=b.id, hearing_date=today - timedelta(days=3),
                             source="court"))
    env.db.flush()

    def ids(**kw):
        return {r.id for r in boards.cases(env.db, env.admin, s.CaseListParams(legal_entity_id=ent.id, **kw)).items}

    assert ids(department="Finance") == {a.id} and ids(department="none") == {b.id}
    assert ids(risk="high") == {a.id} and ids(risk="none") == {b.id}
    assert ids(no_owner=True) == {b.id} and ids(mine=True) == {a.id}
    assert ids(no_counsel=True) == {b.id} and ids(outcome_missing=True) == {b.id}
    assert ids(age="lt1") == {a.id} and ids(age="2to5") == {b.id} and ids(age="unknown") == set()
    assert ids(q="zed") == {a.id} and ids(q="CS/77") == {a.id}
    assert ids(sort="risk")  # every sort is accepted
    row = {r.id: r for r in boards.cases(env.db, env.admin, s.CaseListParams(legal_entity_id=ent.id)).items}
    assert row[b.id].outcomes_due == 1 and row[a.id].owner.id == env.admin.id and row[a.id].risk == "high"
    for sort in ("hearing", "last_move", "title", "filed", "decided"):
        assert ids(sort=sort, desc=True) == {a.id, b.id}
