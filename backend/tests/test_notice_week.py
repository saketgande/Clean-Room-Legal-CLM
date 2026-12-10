"""My week, the fix list and the summary's hearing source (spec 018 A5.8-A5.10).

Failure modes guarded: a diary that cuts day 13 or lets day 14 in, overdue items buried among the coming ones,
a moved hearing still listed, the court's next date missing before hearing rows exist, an outcome form with no
pre-fill, a Review button that would answer 403 for the person looking at it, 'All' open to someone without
`notice:read`, and a fix-list count that disagrees with the list it links to. Service level, rolled-back."""

from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.core.database import new_uuid, utcnow
from app.notices import boards, case_status
from app.notices import schemas as s
from app.notices.court.models import CourtCase, CourtCaseChange, CourtCaseOrder
from app.notices.models import NoticeDeadline, NoticeHearing
from tests import test_notice_actions as _base

env = _base.env


def _case(env, **kw):
    c = CourtCase(org_id=env.org, provider_case_id=new_uuid()[:16].upper(), is_official_cnr=False, **kw)
    env.db.add(c)
    env.db.flush()
    return c


def _mine(env, *, case=None, **kw):
    return env.notice(owner_user_id=env.admin.id, court_case_id=case.id if case else None, **kw)


def _hearing(env, n, day, **kw):
    h = NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=day, source=kw.pop("source", "court"), **kw)
    env.db.add(h)
    env.db.flush()
    return h


def _deadline(env, n, day, **kw):
    d = NoticeDeadline(org_id=env.org, notice_id=n.id, kind=kw.pop("kind", "notice"), due_date=day,
                       source_kind="person", source_label="Reply due", title=kw.pop("title", None), **kw)
    env.db.add(d)
    env.db.flush()
    return d


def _week(env, **kw):
    return boards.week(env.db, env.admin, s.WeekParams(**kw))


def test_diary_window_day_13_in_day_14_out_and_overdue_first(env):
    """The diary runs today..today+13: day 13 is in, day 14 out, overdue deadlines come before everything, a
    moved hearing is dropped, and a past hearing row is an outcome to record, not a diary line."""
    today = case_status.local_today()
    n = _mine(env, subject="Alpha")
    in13, out14 = _hearing(env, n, today + timedelta(days=13)), _hearing(env, n, today + timedelta(days=14))
    moved = _hearing(env, n, today + timedelta(days=2), outcome="moved")
    past = _hearing(env, n, today - timedelta(days=4))
    late = _deadline(env, n, today - timedelta(days=6), title="Overdue reply")
    soon = _deadline(env, n, today + timedelta(days=1), title="Soon reply")
    env.db.flush()
    w = _week(env)
    mine = [d for d in w.diary if d.notice_id == n.id]
    assert [(d.kind, d.date) for d in mine] == [
        ("deadline", late.due_date), ("deadline", soon.due_date), ("hearing", in13.hearing_date)]
    assert mine[0].overdue and not mine[1].overdue and mine[0].deadline_label == "Overdue reply"
    assert out14.id not in {d.hearing_id for d in mine} and moved.id not in {d.hearing_id for d in mine}
    assert past.id in {o.hearing_id for o in w.outcomes_due} and w.diary_total >= 3
    assert w.today == today


def test_court_next_date_shows_without_a_row_and_is_not_doubled(env):
    """Before hearing rows exist the court's next date still shows; once a row holds that date it shows once."""
    today = case_status.local_today()
    c = _case(env, next_hearing_date=today + timedelta(days=5), stage="Arguments")
    n = _mine(env, case=c)
    got = [d for d in _week(env).diary if d.notice_id == n.id]
    assert len(got) == 1 and got[0].hearing_id is None and got[0].stage == "Arguments"
    _hearing(env, n, c.next_hearing_date, purpose="Arguments")
    got = [d for d in _week(env).diary if d.notice_id == n.id]
    assert len(got) == 1 and got[0].hearing_id and got[0].court_status == "hearing_scheduled"


def test_scope_mine_excludes_other_peoples_cases_and_all_needs_read(env):
    """'Mine' is the viewer's own; 'All' is 403 without notice:read, never an empty list."""
    today = case_status.local_today()
    other = env.person()
    theirs = env.notice(owner_user_id=other.id)
    _deadline(env, theirs, today + timedelta(days=1))
    ours = _mine(env)
    _deadline(env, ours, today + timedelta(days=1))
    assert {d.notice_id for d in _week(env).diary} >= {ours.id}
    assert theirs.id not in {d.notice_id for d in _week(env).diary}
    assert theirs.id in {d.notice_id for d in _week(env, scope="all").diary}
    env.perms["value"] = {"notice:assigned"}
    with pytest.raises(HTTPException) as exc:
        _week(env, scope="all")
    assert exc.value.status_code == 403


def test_outcomes_due_prefills_from_the_court_record(env):
    """A passed hearing with no outcome carries the court's later date and its business text, and the
    owner may record it while a stranger may not."""
    today = case_status.local_today()
    past = today - timedelta(days=6)
    c = _case(env, next_hearing_date=today + timedelta(days=20), court_name="High Court",
              record={"hearings": [{"hearing_date": past.isoformat(), "purpose": "Orders", "business": "Reply filed"}]})
    n = _mine(env, case=c)
    h = _hearing(env, n, past, purpose="Orders")
    due = next(o for o in _week(env).outcomes_due if o.hearing_id == h.id)
    assert due.suggested_next_date == c.next_hearing_date and due.court_business == "Reply filed"
    assert due.can_record and due.court_name == "High Court"
    stranger = env.person()
    n.owner_user_id = stranger.id
    env.db.flush()
    env.perms["value"] = {"notice:assigned", "notice:read"}
    due = next(o for o in _week(env, scope="all").outcomes_due if o.hearing_id == h.id)
    assert not due.can_record
    # a court date that is not after the hearing is no suggestion
    c.next_hearing_date = past
    env.db.flush()
    due = next(o for o in _week(env, scope="all").outcomes_due if o.hearing_id == h.id)
    assert due.suggested_next_date is None


def test_recent_updates_can_review_and_on_file_items(env):
    """can_review is true only for an unreviewed change row the viewer may act on; day-one orders and decisions
    are 'On file' and never reviewable; reviewed ones and other kinds are not offered."""
    today = case_status.local_today()
    c = _case(env, decision_date=today - timedelta(days=2))
    n = _mine(env, case=c)
    now = utcnow()
    ch = CourtCaseChange(org_id=env.org, court_case_id=c.id, field="status", source="court_record",
                         fetched_at=now, alert_kind="status", old_value="A", new_value="B")
    hearing_move = CourtCaseChange(org_id=env.org, court_case_id=c.id, field="next_hearing_date",
                                   source="court_record", fetched_at=now, alert_kind="hearing")
    done = CourtCaseChange(org_id=env.org, court_case_id=c.id, field="stage", source="court_record",
                           fetched_at=now, alert_kind="stage", reviewed_at=now)
    old = CourtCaseChange(org_id=env.org, court_case_id=c.id, field="stage", source="court_record",
                          fetched_at=now - timedelta(days=30), alert_kind="stage")
    env.db.add_all([ch, hearing_move, done, old, CourtCaseOrder(
        org_id=env.org, court_case_id=c.id, provider_order_ref="r1", kind="judgment", baseline=True,
        order_date=today - timedelta(days=3))])
    env.db.flush()
    by = {u.id: u for u in _week(env).recent if u.notice_id == n.id}
    assert hearing_move.id not in by and old.id not in by
    assert by[ch.id].can_review and not by[done.id].can_review and by[ch.id].source == "change"
    record = [u for u in by.values() if u.source == "record"]
    assert {u.kind for u in record} == {"order", "decided"} and not any(u.can_review for u in record)
    n.owner_user_id = env.person().id
    env.db.flush()
    env.perms["value"] = {"notice:assigned", "notice:read"}
    by = {u.id: u for u in _week(env, scope="all").recent if u.notice_id == n.id}
    assert not by[ch.id].can_review


def test_metrics_and_court_data(env):
    """Department and risk counts include 'not set'; the side split has both keys; stale cases are counted."""
    c = _case(env, sync_state="stale")
    n = _mine(env, case=c, department="Finance", risk="high")
    w = _week(env)
    assert w.metrics.side.keys() == {"us", "them"} and w.court_data.stale_cases >= 1
    assert any(r.key == "Finance" and r.count >= 1 for r in w.metrics.department)
    assert any(r.key == "high" for r in w.metrics.risk)
    assert n.id and w.court_data.sync_on in (True, False)


def test_fix_list_counts_match_the_filters_and_need_read(env):
    """Each fix section's count moves by exactly the cases that belong to it, and a viewer without
    notice:read gets 403."""
    today = case_status.local_today()

    def counts():
        return {x.key: x.count for x in boards.fix_list(env.db, env.admin).sections}

    before = counts()
    c = _case(env, sync_state="failing")
    n = env.notice(court_case_id=c.id)  # no owner, department, risk or counsel
    env.db.add(CourtCaseOrder(org_id=env.org, court_case_id=c.id, provider_order_ref="p", kind="interim"))
    _hearing(env, n, today - timedelta(days=2))
    env.db.flush()
    after = counts()
    for key in ("outcome_missing", "no_owner", "no_department", "no_risk", "no_counsel",
                "orders_not_downloaded", "court_stale"):
        assert after[key] - before[key] == 1, key
    assert list(after) == ["outcome_missing", "no_owner", "no_department", "no_risk", "no_counsel",
                           "orders_not_downloaded", "court_stale", "found_to_review"]
    env.perms["value"] = {"notice:assigned"}
    with pytest.raises(HTTPException) as exc:
        boards.fix_list(env.db, env.admin)
    assert exc.value.status_code == 403


def test_summary_hearings_use_the_diary_source(env):
    """hearings_this_month counts tracked rows, the court's next date and hearing deadlines on cases with no
    court record, the same ones the diary lists, and the next hearing is the earliest of them."""
    today = case_status.local_today()
    before = env.svc.summary(env.admin).hearings_this_month
    c = _case(env, next_hearing_date=today)
    _mine(env, case=c)
    n2 = _mine(env, case=_case(env))
    _hearing(env, n2, today)
    n3 = _mine(env)  # no court record: its hearing deadline counts
    _deadline(env, n3, today, kind="hearing", title="Hearing")
    n4 = _mine(env, case=_case(env))
    _hearing(env, n4, today, outcome="moved")  # moved: not counted
    env.db.flush()
    sm = env.svc.summary(env.admin)
    assert sm.hearings_this_month - before == 3
    assert sm.next_hearing is not None and sm.next_hearing.hearing_on <= today


def test_new_week_routes_are_declared_before_the_id_route():
    """/notices/week etc. must come before /notices/{notice_id} or they would be read as an id."""
    from app.main import app

    paths = [getattr(r, "path", "") for r in app.routes]
    idx = paths.index("/api/v1/notices/{notice_id}")
    for p in ("week", "fix", "departments", "cases"):
        assert paths.index(f"/api/v1/notices/{p}") < idx
