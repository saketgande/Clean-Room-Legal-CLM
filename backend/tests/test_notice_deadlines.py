"""A notice's deadlines: the AI copies the wording, code counts the date and shows
the sum, a person confirms (spec 018, AC-023..AC-027).

The pure half (count_deadline, reminder_stage_for) is pinned table-style. The row
half runs on the test database inside one transaction that is rolled back (commit is
swapped for flush), so nothing is left behind.
"""

import sys
import types
from datetime import date, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from app.notices import deadlines as dl
from app.notices.deadlines import count_deadline

RECEIPT_15 = {
    "stated": True, "explicit_date": None, "period_count": 15, "period_unit": "days",
    "runs_from": "receipt", "runs_from_text": "of receipt hereof",
    "quote": "reply within 15 days of receipt hereof",
}


def _facts(**over) -> dict:
    return {**RECEIPT_15, **over}


# --- compute_due -----------------------------------------------------------------

def test_receipt_period_counts_from_the_received_date_not_the_notice_date():
    """'within 15 days of receipt' used to be resolved against the notice's own
    date, which gives a deadline days earlier (or later) than the law's."""
    out = count_deadline(_facts(), {'notice_date': date(2026, 9, 30), 'receipt': date(2026, 10, 6)})
    assert out["due"] == date(2026, 10, 21)
    assert out["formula"] == "due Wed 21 Oct 2026 = received Tue 6 Oct 2026 + 15 days"
    assert out["needs_person"] is False


def test_notice_date_period_counts_from_the_notice_date():
    """'within 15 days hereof' runs from the notice's date; the received date is
    irrelevant and must not leak in."""
    out = count_deadline(_facts(runs_from="notice_date"), {'notice_date': date(2026, 10, 1), 'receipt': date(2026, 10, 6)})
    assert out["due"] == date(2026, 10, 16)
    assert "notice dated Thu 1 Oct 2026 + 15 days" in out["formula"]


def test_an_explicit_date_is_taken_as_written():
    """A date the notice writes out, with no period, is the deadline as written."""
    out = count_deadline(_facts(explicit_date="2026-11-02", period_count=None, period_unit=None),
                      {'notice_date': None, 'receipt': None})
    assert out["due"] == date(2026, 11, 2)
    assert out["formula"] == "due Mon 2 Nov 2026 = stated in notice"


def test_a_period_beside_an_explicit_date_is_what_gets_counted():
    """With both, the date used to win — and it is the one the model could have
    worked out itself. Code counts the period and shows the sum instead."""
    out = count_deadline(_facts(explicit_date="2026-11-02"), {'notice_date': None, 'receipt': date(2026, 10, 6)})
    assert out["due"] == date(2026, 10, 21)
    assert "+ 15 days" in out["formula"]


def test_a_period_not_in_the_quote_needs_a_person():
    """A number the model brought in from a statute (the quote says 'within the
    statutory period') must not be counted into a deadline the notice never gave."""
    out = count_deadline(_facts(quote="reply within the statutory period"), {'receipt': date(2026, 10, 6)})
    assert out["due"] is None and out["needs_person"] is True
    assert "not in the quoted sentence" in out["reason"]


def test_clear_days_count_one_day_earlier_and_say_so():
    """'15 clear days' was counted as plain days, a day later than the safe date."""
    out = count_deadline(_facts(clear_days=True, quote="reply within 15 clear days of receipt"),
                      {'receipt': date(2026, 10, 6)})
    assert out["due"] == date(2026, 10, 20)
    assert out["formula"].endswith("+ 15 clear days")


def test_a_weekend_deadline_keeps_its_date():
    """No s.10 roll-forward: a Saturday deadline stays Saturday (the formula shows
    the weekday) because moving it only ever makes the date later."""
    out = count_deadline(_facts(period_count=2, quote="reply within 2 days"), {'notice_date': None, 'receipt': date(2026, 10, 1)})
    assert out["due"] == date(2026, 10, 3)
    assert out["formula"].startswith("due Sat 3 Oct 2026")


def test_business_days_skip_weekends_and_ask_about_holidays():
    """Business days are counted Mon-Fri with no holiday calendar, so the formula
    must tell a person to check holidays."""
    out = count_deadline(_facts(period_count=3, period_unit="business_days", quote="within three business days"),
                      {'notice_date': None, 'receipt': date(2026, 10, 2)})
    assert out["due"] == date(2026, 10, 7)
    assert out["formula"].endswith("(public holidays not counted - please confirm)")


@pytest.mark.parametrize(
    "facts,received,reason_part",
    [
        ({"stated": False}, date(2026, 10, 6), "statutory period may apply"),
        (_facts(runs_from="other", runs_from_text="the date of dispatch"), date(2026, 10, 6), "the date of dispatch"),
        (_facts(runs_from=None, runs_from_text=None), date(2026, 10, 6), "A person must set the date"),
        (_facts(period_count=None), date(2026, 10, 6), "no date or period could be read"),
        (_facts(), None, "received date is not set"),
    ],
)
def test_what_code_cannot_count_gets_no_date_and_needs_a_person(facts, received, reason_part):
    """A statutory period, an anchor code doesn't track, or a missing anchor date
    must produce NO date — a guessed legal deadline is worse than none."""
    out = count_deadline(facts, {'notice_date': date(2026, 10, 1), 'receipt': received})
    assert out["due"] is None and out["formula"] is None
    assert out["needs_person"] is True
    assert reason_part in out["reason"]


def test_no_reading_at_all_is_not_a_needs_person():
    """The mock/heuristic path returns no deadline reading; that must not flag
    every notice as needing a person."""
    assert count_deadline(None, {'notice_date': None, 'receipt': None})["needs_person"] is False

def test_service_anchor_and_order_date_anchor_are_counted():
    """Court orders run 'from service' or 'from the order date'; both anchors exist."""
    out = count_deadline(_facts(runs_from="service"), {"service": date(2026, 10, 1)})
    assert out["due"] == date(2026, 10, 16) and out["anchor_kind"] == "service"
    out = count_deadline(_facts(runs_from="order_date"), {"order_date": date(2026, 10, 1)})
    assert out["due"] == date(2026, 10, 16) and "order dated" in out["formula"]
    assert count_deadline(_facts(runs_from="service"), {})["needs_person"] is True


# --- rows (one rolled-back transaction) -------------------------------------

@pytest.fixture
def env(db_session, monkeypatch):
    import app.models  # noqa: F401  (every table, so FKs resolve on flush)
    from app.auth.models import User
    from app.notices.models import Notice

    user = db_session.query(User).filter(User.org_id.is_not(None)).first()
    if user is None:
        pytest.skip("no user in the test database")
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    notice = Notice(org_id=user.org_id, direction="received", source="upload", review_state="passed",
                    owner_user_id=user.id, received_on=date(2026, 10, 6))
    db_session.add(notice)
    db_session.flush()
    return db_session, user, notice


def test_counted_deadline_is_unconfirmed_with_the_wording_label(env):
    """AC-023: the label quotes the notice and shows the sum; nobody has confirmed it."""
    db, user, notice = env
    row = dl.apply_notice_deadline(db, notice, RECEIPT_15, actor_user_id=user.id)
    assert row.due_date == date(2026, 10, 21)
    assert row.needs_confirmation and row.confirmed_by_user_id is None
    assert row.source_label == ('Counted from the notice: "reply within 15 days of receipt hereof" '
                                "— due Wed 21 Oct 2026 = received Tue 6 Oct 2026 + 15 days")
    assert dl.next_deadline(notice).id == row.id


def test_no_countable_deadline_creates_no_row(env):
    db, user, notice = env
    assert dl.apply_notice_deadline(db, notice, {"stated": False}, actor_user_id=user.id) is None
    assert dl.active_deadlines(notice) == []


def test_confirming_records_who_and_when_and_a_second_confirm_is_refused(env):
    from fastapi import HTTPException

    db, user, notice = env
    row = dl.apply_notice_deadline(db, notice, RECEIPT_15, actor_user_id=user.id)
    dl.confirm_deadline(db, notice, row.id, actor_user_id=user.id)
    assert not row.needs_confirmation and row.confirmed_by_user_id == user.id and row.confirmed_at
    with pytest.raises(HTTPException) as err:
        dl.confirm_deadline(db, notice, row.id, actor_user_id=user.id)
    assert err.value.status_code == 409


def test_database_refuses_a_confirmed_calculated_row_without_a_confirmer(env):
    """AC-024: the CHECK is the last line, if code ever forgets to record the confirmer."""
    db, user, notice = env
    row = dl.apply_notice_deadline(db, notice, RECEIPT_15, actor_user_id=user.id)
    row.needs_confirmation = False
    with pytest.raises(IntegrityError):
        db.flush()


def test_a_changed_received_date_supersedes_and_asks_again(env):
    """AC-026: the old row is kept as history; the new one needs confirming even if the old was."""
    db, user, notice = env
    old = dl.apply_notice_deadline(db, notice, RECEIPT_15, actor_user_id=user.id)
    dl.confirm_deadline(db, notice, old.id, actor_user_id=user.id)
    notice.received_on = date(2026, 10, 8)
    dl.recount_after_anchor_change(db, notice, actor_user_id=user.id)
    (new,) = dl.active_deadlines(notice)
    assert new.due_date == date(2026, 10, 23) and new.needs_confirmation
    assert old.superseded_by_id == new.id and old.superseded_at is not None


def test_recount_with_the_same_date_changes_nothing(env):
    db, user, notice = env
    old = dl.apply_notice_deadline(db, notice, RECEIPT_15, actor_user_id=user.id)
    dl.recount_after_anchor_change(db, notice, actor_user_id=user.id)
    assert [r.id for r in dl.active_deadlines(notice)] == [old.id]


def test_hearing_upsert_supersedes_on_a_new_date_and_cancels_when_it_vanishes(env):
    db, _user, notice = env
    label = dl.court_record_label(None, None)
    a = dl.upsert_hearing_deadline(db, notice, due=date(2026, 12, 1), source_kind="court_record", source_label=label)
    same = dl.upsert_hearing_deadline(db, notice, due=date(2026, 12, 1), source_kind="court_record", source_label=label)
    assert same.id == a.id
    b = dl.upsert_hearing_deadline(db, notice, due=date(2026, 12, 9), source_kind="court_record", source_label=label)
    assert a.superseded_by_id == b.id and not b.needs_confirmation
    assert dl.upsert_hearing_deadline(db, notice, due=None, source_kind="court_record", source_label=label) is None
    assert dl.active_deadlines(notice) == [] and b.cancelled_at is not None


def test_person_deadline_replace_and_cancel_labels(env):
    db, user, notice = env
    p = dl.add_person_deadline(db, notice, due_date=date(2026, 11, 1), title="File reply", actor_user_id=user.id)
    assert p.source_label.startswith(f"Entered by {user.full_name} on ")
    q = dl.replace_deadline(db, notice, p.id, due_date=date(2026, 11, 5), note="extended", actor_user_id=user.id)
    assert p.superseded_by_id == q.id
    dl.cancel_deadline(db, notice, q.id, reason="withdrawn", actor_user_id=user.id)
    assert dl.active_deadlines(notice) == []


def test_order_deadline_counts_from_the_order_date_once(env):
    from app.notices.court.models import CourtCase, CourtCaseOrder

    db, _user, notice = env
    case = CourtCase(org_id=notice.org_id, provider_case_id="TESTCNR000000001", is_official_cnr=True)
    db.add(case)
    db.flush()
    order = CourtCaseOrder(org_id=notice.org_id, court_case_id=case.id, provider_order_ref="o-1",
                           kind="interim", order_date=date(2026, 10, 1))
    db.add(order)
    db.flush()
    row = dl.create_order_deadline(db, notice, order=order, facts=_facts(runs_from="order_date"))
    assert row.kind == "order" and row.due_date == date(2026, 10, 16) and row.needs_confirmation
    assert row.source_label.startswith("Counted from the order of ")
    assert dl.create_order_deadline(db, notice, order=order, facts=_facts(runs_from="order_date")) is None


@pytest.fixture
def sent_alerts(monkeypatch):
    calls = []
    mod = types.ModuleType("app.notices.alerts")
    mod.alert = lambda db, **kw: calls.append(kw) or True
    monkeypatch.setitem(sys.modules, "app.notices.alerts", mod)
    return calls


def test_each_stage_is_sent_once_per_deadline_and_unconfirmed_says_so(env, sent_alerts):
    """AC-025: a re-run sends nothing; the calculated date is labelled in the subject."""
    db, user, notice = env
    due = date(2026, 10, 21)
    dl.apply_notice_deadline(db, notice, RECEIPT_15, actor_user_id=user.id)
    day = due - timedelta(days=5)
    assert dl.run_deadline_reminders(db, today=day)["sent"] == 1
    assert dl.run_deadline_reminders(db, today=day)["sent"] == 0
    assert dl.run_deadline_reminders(db, today=due - timedelta(days=1))["sent"] == 1
    assert [c["event_type"] for c in sent_alerts] == ["notice.reminder.t7", "notice.reminder.t3"]
    assert dl.UNCONFIRMED in sent_alerts[0]["subject"]


@pytest.mark.parametrize("stop", ["responded", "closed", "not_owned"])
def test_reminders_stop_when_answered_closed_or_not_owned(env, sent_alerts, stop):
    """AC-027: no chasing once the work is done (closed covers 'not ours')."""
    db, user, notice = env
    dl.apply_notice_deadline(db, notice, RECEIPT_15, actor_user_id=user.id)
    if stop == "not_owned":
        notice.owner_user_id = None
    else:
        notice.status = stop
        if stop == "closed":
            notice.closure_reason = "not_ours"
    db.flush()
    assert dl.run_deadline_reminders(db, today=date(2026, 10, 22))["sent"] == 0
    assert sent_alerts == []
