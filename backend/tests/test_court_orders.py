"""New court orders and the deadlines they state (spec 018, FR-086 to FR-088).

Failure modes guarded: fetching text for an order that was already there (baseline: paid call,
alert flood), a missing order text silently leaving no deadline and no word to the owner, a
deadline counted by the model instead of code, an order deadline that arrives pre-confirmed, a
deadline filed on a closed notice or missed on a second open notice of the case, and a failed
model call replaced by a guessed date. Mock provider; the model is stubbed; nothing commits.
"""

import asyncio
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import select

import app.models  # noqa: F401
from app.ai.schemas import DeadlineWording, OrderDeadlineOutput
from app.auth.models import User
from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.integrations import _ecourts_mock as m
from app.jobs.models import JobRun
from app.notices.court import matching, orders
from app.notices.court.models import CourtCaseOrder
from app.notices.court.provider_calls import CourtCalls
from app.notices.models import Notice, NoticeDeadline
from app.notifications.models import Notification

QUOTE = "Reply to be filed within 15 days of this order."


@pytest.fixture
def env(monkeypatch):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: None)
    queued: list[str] = []
    monkeypatch.setattr(orders, "dispatch_job", lambda db, job: queued.append(job.id))
    org = admin.org_id
    pc = CourtCalls(db, org, purpose="link").get_case(m.NEW_ORDER_CNR)
    case = matching._case_row(db, org, pc)

    def notice(status="open", **extra):
        n = Notice(org_id=org, direction="received", source="upload", review_state="passed", status=status,
                   closure_reason="closed" if status == "closed" else None, owner_user_id=admin.id, court_case_id=case.id, court_match_state="linked", **extra)
        db.add(n)
        db.flush()
        return n

    def order(ref="ord-2", **kw):
        o = CourtCaseOrder(org_id=org, court_case_id=case.id, provider_order_ref=ref, kind="interim",
                           order_date=m.date(2026, 11, 20), text_state="pending", deadline_state="pending", **kw)
        db.add(o)
        db.flush()
        return o

    def fetch():
        return orders.fetch_new_order_texts(db, org, until=time.monotonic() + 60)

    def read(o, output=None, boom=None):
        job = JobRun(org_id=org, job_type="notice_order_reading", resource_type="court_case_order",
                     resource_id=o.id, status="running")
        db.add(job)
        db.flush()

        async def structured(*a, **kw):
            if boom:
                raise boom
            return SimpleNamespace(data=output, call_id="c1", model="mock")

        monkeypatch.setattr(orders, "gateway_for", lambda: SimpleNamespace(structured=structured))
        asyncio.run(orders.run_order_reading_job(db, job))
        return job

    def notes(kind):
        return list(db.scalars(select(Notification).where(
            Notification.org_id == org, Notification.channel == "in_app",
            Notification.event_type == f"notice.court_order_{kind}")))

    e = SimpleNamespace(db=db, org=org, case=case, notice=notice, order=order, fetch=fetch, read=read,
                        notes=notes, queued=queued)
    yield e
    db.rollback()
    db.close()


def _out(**kw):
    base = dict(stated=True, period_count=15, period_unit="days", runs_from="order_date", quote=QUOTE)
    return OrderDeadlineOutput(deadlines=[DeadlineWording(**{**base, **kw})], confidence="high")


def _active(db, n):
    return list(db.scalars(select(NoticeDeadline).where(
        NoticeDeadline.notice_id == n.id, NoticeDeadline.kind == "order",
        NoticeDeadline.cancelled_at.is_(None))))


def test_new_order_text_is_fetched_once_and_its_reading_queued(env):
    o = env.order("ord-2")
    assert env.fetch() == 1
    assert o.text_state == "fetched" and "15 days" in o.text and len(env.queued) == 1
    assert env.fetch() == 0  # not fetched twice


def test_scheduler_fetch_stores_the_pdf_with_the_text_from_one_call(env):
    """One paid call must give both the text and the file, or opening the order pays twice."""
    o = env.order("ord-2")
    assert env.fetch() == 1
    assert o.storage_object_id and o.has_file and o.text_state == "fetched"
    assert o.retrieved_at is not None  # "when the court record was retrieved" is a date of its own


def test_baseline_orders_are_never_fetched(env):
    o = env.order("ord-2", baseline=True)
    o.text_state = "skipped"
    assert env.fetch() == 0 and o.text is None and env.queued == []


def test_an_order_with_no_text_tells_the_owner_and_counts_no_deadline(env):
    n = env.notice()
    o = env.order("ord-none")  # the provider has no text for it
    env.fetch()
    assert o.text_state == "unavailable" and o.deadline_state == "no_text" and env.queued == []
    assert [x.body for x in env.notes("text_unavailable")] and _active(env.db, n) == []
    assert "no deadline was counted" in env.notes("text_unavailable")[0].subject


def test_order_deadline_counts_from_order_date_unconfirmed_on_the_cases_one_case_file(env):
    """One live notice per case (D1): a merged paper notice (soft-deleted) gets no date of its own."""
    merged = env.notice(deleted_at=utcnow())
    a = env.notice()
    merged.merged_into_id = a.id
    o = env.order("ord-2")
    env.fetch()
    job = env.read(o, _out())
    assert job.status == "succeeded" and o.deadline_state == "read"
    (d,) = _active(env.db, a)
    assert str(d.due_date) == "2026-12-05" and d.needs_confirmation and d.source_kind == "order_wording"
    assert d.anchor_kind == "order_date" and d.court_order_id == o.id
    assert _active(env.db, merged) == []


def test_wording_code_cannot_count_tells_the_owner_and_adds_no_date(env):
    n = env.notice()
    o = env.order("ord-2", text="x")
    env.read(o, _out(runs_from="other", runs_from_text="the next hearing"))
    assert _active(env.db, n) == [] and len(env.notes("hand_set")) == 1


def test_a_failed_model_call_leaves_no_deadline_and_says_why(env):
    n = env.notice()
    o = env.order("ord-2", text="x")
    job = env.read(o, boom=RuntimeError("boom"))
    assert job.status == "failed" and o.deadline_state == "failed" and job.error_message
    assert "boom" not in job.error_message and _active(env.db, n) == []


def test_an_order_stating_no_deadline_is_none_found(env):
    n = env.notice()
    o = env.order("ord-2", text="Adjourned.")
    job = env.read(o, OrderDeadlineOutput(deadlines=[], confidence="high"))
    assert job.status == "succeeded" and o.deadline_state == "none_found" and _active(env.db, n) == []
