"""Hearings and outcomes on a case file (spec 018 A5.5).

Failure modes guarded: a row made for every one of a case's 92 old hearings, a past next date turned into a
tracked hearing, a court-moved date left as a live duplicate, a passed hearing given an outcome nobody
recorded, a person's date and the court's becoming two rows, a ruling saved with no result (or a result
on an adjournment), a next date before the hearing, a stranger recording an outcome, and a correction
that leaves no audit row. Service level, one rolled-back transaction."""

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.notices import hearings
from app.notices import schemas as s
from app.notices.case_status import local_today
from app.notices.models import NoticeHearing
from tests import test_notice_actions as _base
from tests.test_notice_workflow import _raises

env = _base.env
TODAY = local_today()


def _day(n: int) -> date:
    return TODAY + timedelta(days=n)


def _case(env, next_date=None, hearings_record=None, **kw):
    from app.core.database import new_uuid
    from app.notices.court.models import CourtCase

    c = CourtCase(org_id=env.org, provider_case_id=new_uuid()[:16].upper(), is_official_cnr=False, stage="Evidence",
                  next_hearing_date=next_date, record={"hearings": hearings_record or []}, **kw)
    env.db.add(c)
    env.db.flush()
    return c


def _linked(env, next_date=None, **kw):
    c = _case(env, next_date, **kw)
    n = env.notice(owner_user_id=env.admin.id, court_case_id=c.id, court_match_state="linked")
    return c, n


def _rows(env, n):
    return {r.hearing_date: r for r in env.db.query(NoticeHearing).filter_by(notice_id=n.id)}


def _past(env, n, days=3):
    h = NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=_day(-days), source="court")
    env.db.add(h)
    env.db.flush()
    return h


def test_link_adds_a_row_only_for_a_future_date_never_the_old_history(env):
    """A dev case has 92 old hearings; only the next date, and only when it has not passed, is tracked."""
    old = [{"hearing_date": _day(-i).isoformat(), "purpose": "Old"} for i in range(1, 30)]
    c, n = _linked(env, _day(10), hearings_record=old + [{"hearing_date": _day(10).isoformat(), "purpose": "Arguments"}])
    hearings.sync_from_case(env.db, c)
    hearings.sync_from_case(env.db, c)  # a link and the first sync both call it: still one row
    rows = _rows(env, n)
    assert list(rows) == [_day(10)] and rows[_day(10)].source == "court" and rows[_day(10)].purpose == "Arguments"
    c2, n2 = _linked(env, _day(-4))
    hearings.sync_from_case(env.db, c2)
    assert _rows(env, n2) == {}


def test_a_court_moved_future_date_is_marked_moved_and_gets_a_new_row(env):
    """Left alone, the old date would stay a live hearing next to the new one."""
    c, n = _linked(env, _day(10))
    hearings.sync_from_case(env.db, c)
    c.next_hearing_date = _day(25)
    hearings.sync_from_case(env.db, c, old_next=_day(10))
    rows = _rows(env, n)
    old = rows[_day(10)]
    assert (old.outcome, old.next_date, old.recorded_by_user_id) == ("moved", _day(25), None)
    assert rows[_day(25)].outcome is None
    lst = hearings.list_for(env.db, env.admin, n)
    assert [h.hearing_date for h in lst.upcoming if h.outcome != "moved"] == [_day(25)]


def test_a_passed_date_stays_outcome_to_record_and_only_the_new_row_is_added(env):
    """The court moving on after a hearing is not an outcome: nobody said what happened on that day."""
    c, n = _linked(env, _day(-2))
    old = _past(env, n, 2)
    c.next_hearing_date = _day(30)
    hearings.sync_from_case(env.db, c, old_next=_day(-2))
    rows = _rows(env, n)
    assert rows[_day(-2)].outcome is None and rows[_day(30)].source == "court"
    h = next(x for x in hearings.list_for(env.db, env.admin, n).past if x.id == old.id)
    assert h.outcome_due is True


def test_a_person_added_date_and_the_courts_are_the_same_row(env):
    """The unique (notice, date): the court later giving the same date must not make a second hearing."""
    c, n = _linked(env, None)
    out = hearings.add(env.db, env.admin, n, s.HearingCreate(hearing_date=_day(7), purpose="Mentioned in the notice"))
    again = hearings.add(env.db, env.admin, n, s.HearingCreate(hearing_date=_day(7)))  # no error, no second row
    assert [h.source for h in out.upcoming] == ["person"] and len(again.upcoming) == 1
    c.next_hearing_date = _day(7)
    hearings.sync_from_case(env.db, c, old_next=None)
    rows = _rows(env, n)
    assert len(rows) == 1 and rows[_day(7)].source == "person" and rows[_day(7)].purpose == "Mentioned in the notice"


def test_a_result_is_required_for_a_ruling_and_refused_otherwise(env):
    """`against` fires the ruling-against-us workflow, so a ruling without a result, or an adjournment
    carrying one, would send the wrong signal."""
    _, n = _linked(env, None)
    h = _past(env, n)
    for body in (dict(outcome="order_passed"), dict(outcome="decided"), dict(outcome="adjourned", result="against")):
        _raises(422, hearings.record_outcome, env.db, env.admin, n, h.id, s.OutcomeRequest(**body))
    with pytest.raises(ValidationError):  # the court alone marks a hearing moved
        s.OutcomeRequest(outcome="moved")
    out = hearings.record_outcome(env.db, env.admin, n, h.id, s.OutcomeRequest(outcome="order_passed", result="against"))
    assert out.past[0].result == "against" and out.past[0].outcome_due is False


def test_next_date_must_follow_the_hearing_and_creates_the_next_row(env):
    """A next date on or before the hearing is a typo; a good one is the next hearing to follow."""
    _, n = _linked(env, None)
    h = _past(env, n, 3)
    for bad in (_day(-3), _day(-5)):
        _raises(422, hearings.record_outcome, env.db, env.admin, n, h.id,
                s.OutcomeRequest(outcome="adjourned", next_date=bad))
    out = hearings.record_outcome(env.db, env.admin, n, h.id,
                                  s.OutcomeRequest(outcome="adjourned", next_date=_day(20), note="Reply due"))
    assert [x.hearing_date for x in out.upcoming] == [_day(20)] and out.upcoming[0].source == "person"
    assert out.past[0].next_date == _day(20) and out.past[0].note == "Reply due"
    _raises(404, hearings.record_outcome, env.db, env.admin, env.notice(), h.id, s.OutcomeRequest(outcome="other"))


def test_who_may_record_or_add_owner_legal_team_and_nobody_else(env):
    """Seeing a case is not enough to rule on it: a viewer gets 403, not a silent success."""
    other = env.person()
    _, n = _linked(env, None)
    n.owner_user_id = other.id
    h = _past(env, n)
    env.perms["value"] = {"notice:assigned", "notice:read"}
    _raises(403, hearings.record_outcome, env.db, env.admin, n, h.id, s.OutcomeRequest(outcome="other"))
    _raises(403, hearings.add, env.db, env.admin, n, s.HearingCreate(hearing_date=_day(3)))
    assert hearings.list_for(env.db, env.admin, n).can_record is False
    env.perms["value"] = {"notice:assigned", "notice:update"}  # the legal team
    assert hearings.list_for(env.db, env.admin, n).can_record is True
    hearings.record_outcome(env.db, env.admin, n, h.id, s.OutcomeRequest(outcome="other"))
    n.owner_user_id = env.admin.id  # the owner, with nothing else
    env.perms["value"] = {"notice:assigned"}
    assert hearings.add(env.db, env.admin, n, s.HearingCreate(hearing_date=_day(3))).can_add is True
    n.status = "closed"
    _raises(409, hearings.add, env.db, env.admin, n, s.HearingCreate(hearing_date=_day(4)))


def test_a_correction_is_audited_again_and_only_by_the_recorder_or_legal_team(env):
    """The record of what the court did is evidence: a changed outcome must leave its own audit row."""
    _, n = _linked(env, None)
    h = _past(env, n)
    hearings.record_outcome(env.db, env.admin, n, h.id, s.OutcomeRequest(outcome="adjourned", next_date=_day(9)))
    assert _base._audited(env, n, "notice.hearing_outcome_recorded") == 1
    env.perms["value"] = {"notice:assigned"}
    other = env.person()
    n.owner_user_id = other.id
    _raises(403, hearings.record_outcome, env.db, other, n, h.id, s.OutcomeRequest(outcome="reserved"))
    env.perms["value"] = {"notice:assigned", "notice:update"}
    out = hearings.record_outcome(env.db, other, n, h.id, s.OutcomeRequest(outcome="reserved"))
    assert out.past[0].outcome == "reserved"
    assert _base._audited(env, n, "notice.hearing_outcome_corrected") == 1
    assert "hearing_outcome" in _base._kinds(env, n)


def test_a_moved_hearing_cannot_be_recorded_over(env):
    """The court moved it; what happened is on the new date's row."""
    c, n = _linked(env, _day(10))
    hearings.sync_from_case(env.db, c)
    c.next_hearing_date = _day(12)
    hearings.sync_from_case(env.db, c, old_next=_day(10))
    moved = _rows(env, n)[_day(10)]
    with pytest.raises(HTTPException) as e:
        hearings.record_outcome(env.db, env.admin, n, moved.id, s.OutcomeRequest(outcome="other"))
    assert e.value.status_code in (409, 422)
