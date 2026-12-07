"""Who raised a notice (spec 018, Addendum A2.2, T054).

Failure modes guarded: a respondent labelled as the filer (or the reverse), a person's
choice overwritten by the next check, a court-record change that never reaches the label,
and the new list tabs / sort / summary figures leaking notices the viewer may not see.
Harness: same as test_notice_register_filters (rolled-back transaction, perms patched).
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import select

import app.models
from app.auth.models import User
from app.core import deps, org_access
from app.core.database import SessionLocal, new_uuid
from app.main import app
from app.notices import access, checks, raised_by
from app.notices import routes as nr
from app.notices.court.models import CourtCase
from app.notices.models import Notice, NoticeDeadline, NoticeEvent
from app.parties.models import LegalEntity

ALL = {"notice:assigned", "notice:read", "notice:create", "notice:update", "admin_panel:access"}
LIST, SUMMARY = "/api/v1/notices", "/api/v1/notices/summary"
OURS = "Acme Private Limited"


# ------------------------------------------------------------------ decide (pure)

@pytest.mark.parametrize("role,expected", [
    ("petitioner", "us"), ("complainant", "us"), ("appellant", "us"), ("applicant", "us"),
    ("respondent", "them"), ("accused", "them"),
])
def test_decide_by_our_role_in_the_record(role, expected):
    """Our side in the record wins over the direction."""
    direction = "sent" if expected == "them" else "received"
    got, reason = raised_by.decide(
        direction=direction, our_names=[OURS],
        parties=[{"name": "Acme Pvt. Ltd.", "role": role}, {"name": "Beta Co", "role": "other"}])
    assert got == expected and role in reason


def test_decide_names_the_other_side_when_we_are_the_respondent():
    got, reason = raised_by.decide(
        direction="received", our_names=[OURS],
        parties=[{"name": "Beta Co", "role": "petitioner"}, {"name": OURS, "role": "respondent"}])
    assert got == "them" and "Beta Co is the petitioner" in reason


@pytest.mark.parametrize("parties", [
    [], ["Acme Private Limited"], [{"name": "Beta", "role": "petitioner"}],
    [{"name": OURS, "role": "petitioner"}, {"name": OURS, "role": "respondent"}],  # mixed
    [{"name": OURS, "role": "other"}],
])
def test_decide_falls_back_to_direction(parties):
    assert raised_by.decide(direction="sent", our_names=[OURS], parties=parties) == (
        "us", "We sent this notice.")
    assert raised_by.decide(direction="received", our_names=[OURS], parties=parties) == (
        "them", "We received this notice.")


# ------------------------------------------------------------------ with a database

@pytest.fixture
def env(monkeypatch, client):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    who = {"perms": set(ALL)}
    monkeypatch.setattr(access, "viewer_permissions", lambda _db, user: who["perms"])
    monkeypatch.setattr(org_access, "effective_permission_values", lambda _db, *, user: who["perms"])
    app.dependency_overrides[deps.get_current_user] = lambda: admin
    app.dependency_overrides[deps.get_db] = lambda: db
    app.dependency_overrides[nr._NOTICES_VIEW] = lambda: None

    class E:
        pass

    e = E()
    e.db, e.admin, e.client, e.who = db, admin, client, who
    uid = new_uuid()[:8]
    ent = LegalEntity(org_id=admin.org_id, name=f"Rb{uid} Private Limited", aliases=[f"Rb{uid} Pvt Ltd"])
    db.add(ent)
    db.flush()
    e.ent = ent

    def notice(**kw):
        n = Notice(**{"org_id": admin.org_id, "direction": "received", "source": "upload",
                      "review_state": "passed", "status": "open", "subject": "Demand",
                      "legal_entity_id": ent.id, **kw})
        db.add(n)
        db.flush()
        return n

    def ids(**params):
        r = client.get(LIST, params={"legal_entity_id": ent.id, "page_size": 200, **params})
        assert r.status_code == 200, r.text
        return [i["id"] for i in r.json()["items"]]

    e.notice, e.ids = notice, ids
    yield e
    app.dependency_overrides.pop(nr._NOTICES_VIEW, None)
    db.rollback()
    db.close()


def _kinds(env, n):
    env.db.flush()
    return set(env.db.scalars(select(NoticeEvent.kind).where(NoticeEvent.notice_id == n.id)))


def test_court_linked_refresh_flips_and_records_history(env):
    """We are the respondent in the linked case: a notice we 'received' is still raised by them;
    when the record says we are the petitioner, the label flips and one history row says so."""
    case = CourtCase(org_id=env.admin.org_id, provider_case_id=new_uuid()[:16].replace("-", "0"),
                     is_official_cnr=False, sync_state="ok",
                     parties=[{"name": env.ent.name, "role": "respondent"}, {"name": "Z", "role": "petitioner"}])
    env.db.add(case)
    env.db.flush()
    n = env.notice(court_case_id=case.id, direction="sent")
    raised_by.refresh(env.db, n, actor_user_id=env.admin.id)
    assert (n.raised_by, n.raised_by_source) == ("them", "auto")  # the record beats the direction
    case.parties = [{"name": env.ent.name, "role": "petitioner"}]
    raised_by.refresh(env.db, n, actor_user_id=env.admin.id)
    assert n.raised_by == "us" and "petitioner" in n.raised_by_reason
    assert "raised_by_decided" in _kinds(env, n)


def test_refresh_writes_nothing_when_nothing_changed(env):
    n = env.notice()
    raised_by.refresh(env.db, n, actor_user_id=env.admin.id)
    before = _kinds(env, n)
    raised_by.refresh(env.db, n, actor_user_id=env.admin.id)
    assert _kinds(env, n) == before and n.raised_by_reason == "We received this notice."


def test_person_choice_survives_settle_and_null_hands_back(env):
    """A person's word sticks through the next check; null returns it to Aegis."""
    n = env.notice()
    r = env.client.patch(f"{LIST}/{n.id}", json={"raised_by": "us"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["raised_by"] == "us" and body["raised_by_source"] == "person"
    assert body["raised_by_reason"].startswith("Set by ")
    checks.settle_review(env.db, n, actor_user_id=env.admin.id)
    assert (n.raised_by, n.raised_by_source) == ("us", "person")
    r = env.client.patch(f"{LIST}/{n.id}", json={"raised_by": None})
    body = r.json()
    assert (body["raised_by"], body["raised_by_source"]) == ("them", "auto")
    assert body["raised_by_reason"] == "We received this notice."
    assert "raised_by_changed" in _kinds(env, n)


def test_review_accepts_raised_by_and_rejects_nonsense(env):
    n = env.notice(review_state="needs_review")
    r = env.client.post(f"{LIST}/{n.id}/review", json={"raised_by": "us"})
    assert r.status_code == 200, r.text
    assert r.json()["raised_by"] == "us" and r.json()["raised_by_source"] == "person"
    assert env.client.patch(f"{LIST}/{n.id}", json={"raised_by": "both"}).status_code == 422


def test_list_filters_raised_by_mine_to_check(env):
    a = env.notice(raised_by="us")
    b = env.notice(raised_by="them", owner_user_id=env.admin.id)
    c = env.notice(review_state="needs_review")
    d = env.notice(court_match_state="needs_confirmation")
    shut = env.notice(status="closed", closure_reason="closed", review_state="needs_review")
    assert env.ids(tab="all", raised_by="us") == [a.id]
    assert set(env.ids(tab="all", raised_by="them")) == {b.id, c.id, d.id, shut.id}
    assert env.ids(tab="mine") == [b.id]
    assert set(env.ids(tab="to_check")) == {c.id, d.id}  # closed ones are not "to check"
    env.who["perms"] = {"notice:assigned"}
    assert env.client.get(LIST, params={"tab": "to_check"}).status_code == 403


def test_sort_deadline_puts_soonest_first_and_nulls_last(env):
    def with_due(days):
        n = env.notice()
        if days is not None:
            env.db.add(NoticeDeadline(org_id=env.admin.org_id, notice_id=n.id, kind="notice",
                                      due_date=date.today() + timedelta(days=days), source_kind="person",
                                      source_label="x", title="t"))
            env.db.flush()
        return n

    none, late, soon = with_due(None), with_due(20), with_due(3)
    assert env.ids(sort="deadline") == [soon.id, late.id, none.id]


def test_sort_priority_ranks_critical_first(env):
    low, crit, none = env.notice(priority="Low"), env.notice(priority="Critical"), env.notice()
    assert env.ids(sort="priority") == [crit.id, low.id, none.id]
    assert env.client.get(LIST, params={"sort": "random"}).status_code == 422


def test_summary_open_raised_hearings_and_tabs(env):
    base = env.client.get(SUMMARY).json()
    env.notice(raised_by="us")
    env.notice(raised_by="them", owner_user_id=env.admin.id)
    env.notice(status="closed", closure_reason="closed", raised_by="us")
    n = env.notice(court_name="High Court of Testing")
    today = date.today()
    env.db.add(NoticeDeadline(org_id=env.admin.org_id, notice_id=n.id, kind="hearing", due_date=today,
                              source_kind="person", source_label="x", title="Hearing"))
    env.db.flush()
    s = env.client.get(SUMMARY).json()
    assert s["open_raised"]["us"] == base["open_raised"]["us"] + 1
    assert s["open_raised"]["them"] == base["open_raised"]["them"] + 2
    assert s["hearings_this_month"] == base["hearings_this_month"] + 1
    assert s["next_hearing"]["hearing_on"] <= today.isoformat()
    assert s["tabs"]["mine"] == base["tabs"]["mine"] + 1
    env.who["perms"] = {"notice:assigned"}
    assert env.client.get(SUMMARY).json()["tabs"]["to_check"] is None


def test_detail_carries_raised_by_workflow_and_legal_requests(env):
    n = env.notice()
    body = env.client.get(f"{LIST}/{n.id}").json()
    assert body["raised_by"] == "them" and body["legal_requests"] == 0
    assert body["workflow"] == {"workflow_id": None, "workflow_name": None, "steps": [], "now": None,
                              "in_court": False}
