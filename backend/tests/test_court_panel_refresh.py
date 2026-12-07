"""The court panel and the buttons on it (spec 018, AC-049..051, AC-077, AC-084;
FR-050..FR-065, FR-073, FR-076).

Failure modes guarded: a typed-in value shown as if the court said it (or the reverse), a
Refresh now that spends the provider's money past 5 a person per hour or while the gate is
closed, a link made without a person, and a hidden notice's court panel leaking (404, not 403).
Drives the real court router on the mock provider; commit -> flush, rolled back at the end.
The spend ledger commits on its own session, so it is stubbed (pinned in its own tests).
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.auth.models import User
from app.core import deps, org_access
from app.core.config import settings
from app.core.database import SessionLocal, new_uuid, utcnow
from app.core.models import AuditLog
from app.integrations import _ecourts_mock as m
from app.main import app
from app.notices import access
from app.notices.court import routes as cr
from app.notices.court.models import CourtCase, CourtCaseCandidate, CourtSyncRun
from app.notices.court.provider_calls import CourtCalls
from app.notices.models import Notice, NoticeDeadline
from app.notices.routes import router as _notices  # noqa: F401  (registers the screen guards)

ALL = {"notice:assigned", "notice:read", "notice:create", "notice:update", "admin_panel:access"}
HR = {"notice:assigned"}


@pytest.fixture
def env(monkeypatch, client):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    monkeypatch.setattr(settings, "ecourts_rate_per_minute", 1000)
    monkeypatch.setattr(settings, "ecourts_rate_per_hour", 100000)
    calls = []
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: calls.append(endpoint))
    monkeypatch.setattr("app.notices.reading._dispatch_court_tick", lambda: None)
    perms = {admin.id: set(ALL)}
    who = {"user": admin}
    effective = lambda _db, *, user: perms.get(user.id, set())
    monkeypatch.setattr(access, "viewer_permissions", lambda _db, user: effective(_db, user=user))
    monkeypatch.setattr(org_access, "effective_permission_values", effective)
    app.dependency_overrides[deps.get_current_user] = lambda: who["user"]
    app.dependency_overrides[deps.get_db] = lambda: db
    for guard in (cr._VIEW, cr._EDIT):
        app.dependency_overrides[guard] = lambda: None

    class E:
        pass

    e = E()

    def notice(**kw):
        n = Notice(**{"org_id": admin.org_id, "direction": "received", "source": "upload",
                      "review_state": "passed", "status": "open", "owner_user_id": admin.id, **kw})
        db.add(n)
        db.flush()
        return n

    def linked(**kw):
        pc = CourtCalls(db, admin.org_id, purpose="link").get_case(m.HIGH_COURT_CNR)
        from app.notices.court import matching

        case = matching._case_row(db, admin.org_id, pc)
        return notice(court_case_id=case.id, court_match_state="linked", court_match_method="cnr_verified", **kw), case

    def as_user(u, p):
        perms[u.id] = set(p)
        who["user"] = u

    def person():
        u = User(org_id=admin.org_id, email=f"{new_uuid()}@t.example", full_name="Hr Person",
                 hashed_password="x", status="active")
        db.add(u)
        db.flush()
        return u

    e.__dict__.update(db=db, admin=admin, notice=notice, linked=linked, as_user=as_user, person=person,
                      client=client, calls=calls, mp=monkeypatch)
    yield e
    db.rollback()
    db.close()
    app.dependency_overrides.clear()


def url(n, tail=""):
    return f"/api/v1/notices/{n.id}/court{tail}"


def test_panel_without_a_case_says_not_verified_and_hidden_notice_is_404(env):
    n = env.notice(court_match_state="none")
    body = env.client.get(url(n)).json()
    assert body["case"] is None and body["values"]["status"]["label"] == "not_verified"
    assert body["gate"] == {"enabled": True, "mode": "mock"}
    other = env.person()
    env.as_user(other, HR)  # not owner, not on a team: the notice must not exist for them
    assert env.client.get(url(n)).status_code == 404


def test_labels_court_record_then_entered_by_then_not_available(env):
    """FR-060: a person's value wins only while it is newer than the last good check."""
    n, case = env.linked()
    v = env.client.get(url(n)).json()["values"]
    assert v["status"]["label"] == "court_record" and v["status"]["value"] == case.status
    case.service_details_probe = None
    case.disposal_type = None
    assert env.client.get(url(n)).json()["values"]["disposal_type"]["label_text"] == "Not available from source"
    r = env.client.post(url(n, "/facts"), json={"stage": "Arguments"})
    assert r.status_code == 200
    st = r.json()["values"]["stage"]
    assert st["label"] == "entered_by" and st["value"] == "Arguments" and st["entered_by"]["id"] == env.admin.id
    case.last_success_at = utcnow() + timedelta(minutes=5)  # the court was asked after the person typed
    assert env.client.get(url(n)).json()["values"]["stage"]["label"] == "court_record"


def test_facts_need_one_value_record_a_change_and_set_the_hearing_deadline(env):
    n, _ = env.linked()
    assert env.client.post(url(n, "/facts"), json={}).status_code == 422
    r = env.client.post(url(n, "/facts"), json={"next_hearing_date": "2027-02-01"})
    assert r.status_code == 200 and r.json()["manual_facts"][0]["field"] == "next_hearing_date"
    assert r.json()["recent_changes"][0]["source"] == "person"
    dl = env.db.scalar(select(NoticeDeadline).where(NoticeDeadline.notice_id == n.id, NoticeDeadline.kind == "hearing"))
    assert dl.source_kind == "person" and str(dl.due_date) == "2027-02-01"
    env.client.post(url(n, "/facts"), json={"next_hearing_date": "2027-03-01"})
    active = env.client.get(url(n)).json()["manual_facts"]
    assert [f["value"] for f in active] == ["2027-03-01"]  # one active value per field
    n.status, n.closure_reason, n.closed_at = "closed", "closed", utcnow()
    env.db.flush()
    assert env.client.post(url(n, "/facts"), json={"status": "x"}).status_code == 409


def test_refresh_needs_a_case_respects_the_gate_and_single_flight(env):
    n = env.notice(court_match_state="none")
    assert env.client.post(url(n, "/refresh")).status_code == 409
    n, _ = env.linked()
    env.calls.clear()  # the fixture's own case lookup
    env.mp.setattr(settings, "court_sync_enabled", False)
    r = env.client.post(url(n, "/refresh"))
    assert r.status_code == 200 and r.json()["outcome"] == "gate_closed" and r.json()["run"] is None
    env.mp.setattr(settings, "court_sync_enabled", True)
    r = env.client.post(url(n, "/refresh"))
    assert r.status_code == 202 and r.json()["outcome"] == "queued" and r.json()["remaining_this_hour"] == 4
    assert r.json()["run"]["trigger"] == "manual" and r.json()["run"]["requested_by"]["id"] == env.admin.id
    r = env.client.post(url(n, "/refresh"))
    assert r.status_code == 200 and r.json()["outcome"] == "already_running"
    assert env.calls == []  # a press only queues; the tick makes the provider call


def test_sixth_refresh_in_an_hour_is_429_with_retry_after_and_no_run(env):
    n, case = env.linked()
    for _ in range(5):
        assert env.client.post(url(n, "/refresh")).status_code == 202
        env.db.execute(CourtSyncRun.__table__.update().where(CourtSyncRun.court_case_id == case.id)
                       .values(status="done", result="unchanged"))
    before = env.db.scalar(select(CourtSyncRun.id).where(CourtSyncRun.court_case_id == case.id).limit(1))
    r = env.client.post(url(n, "/refresh"))
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert "5 times in the last hour" in r.json()["detail"]
    runs = env.db.scalars(select(CourtSyncRun).where(CourtSyncRun.court_case_id == case.id)).all()
    assert len(runs) == 5 and before
    panel = env.client.get(url(n)).json()
    assert panel["refresh"]["allowed"] is False and panel["refresh"]["remaining_this_hour"] == 0


def test_search_by_name_stores_candidates_and_validates(env):
    n = env.notice(court_match_state="needs_confirmation")
    assert env.client.post(url(n, "/search"), json={}).status_code == 422
    r = env.client.post(url(n, "/search"), json={"party_name": m.MULTI_NAME})
    assert r.status_code == 200 and len(r.json()) >= 2
    assert env.db.scalars(select(CourtCaseCandidate).where(CourtCaseCandidate.notice_id == n.id)).all()
    assert env.client.post(url(n, "/search"), json={"cnr": m.UNKNOWN_CNR}).json() == []
    # a tribunal id is not typed in; it must be picked from the results
    env.mp.setattr(m, "TRIBUNAL_CNR", m.TRIBUNAL_CNR)
    assert env.client.post(url(n, "/search"), json={"cnr": m.DISTRICT_CNR}).status_code == 200
    env.mp.setattr(settings, "court_sync_enabled", False)
    assert env.client.post(url(n, "/search"), json={"party_name": "Acme"}).status_code == 409


def test_search_and_link_need_the_update_permission(env):
    n = env.notice(court_match_state="needs_confirmation")
    hr = env.person()
    n.owner_user_id = hr.id
    env.db.flush()  # sessions here do not autoflush
    env.as_user(hr, HR)
    assert env.client.post(url(n, "/search"), json={"party_name": "Acme"}).status_code == 403
    assert env.client.post(url(n, "/link"), json={"candidate_id": "x"}).status_code == 403
    # owner-or-U: the owner may type facts without the update permission
    r = env.client.post(url(n, "/facts"), json={"status": "Pending"})
    assert r.status_code == 200, r.text


def test_link_by_a_person_then_unlink_stops_checks(env):
    n = env.notice(court_match_state="needs_confirmation")
    env.client.post(url(n, "/search"), json={"cnr": m.HIGH_COURT_CNR})
    cand = env.db.scalar(select(CourtCaseCandidate).where(CourtCaseCandidate.notice_id == n.id))
    assert env.client.post(url(n, "/link"), json={"candidate_id": "nope"}).status_code == 404
    r = env.client.post(url(n, "/link"), json={"candidate_id": cand.id})
    assert r.status_code == 200
    body = r.json()
    assert body["match"]["state"] == "linked" and body["match"]["method"] == "confirmed_by_person"
    assert body["match"]["linked_by"]["id"] == env.admin.id and body["case"]["provider_case_id"] == m.HIGH_COURT_CNR
    assert body["last_run"] is None  # no `link` sync run any more: the case was fetched once, on linking
    r = env.client.post(url(n, "/unlink"), json={"note": "wrong case"})
    assert r.status_code == 200 and r.json()["case"] is None and r.json()["match"]["state"] == "left_unlinked"
    case = env.db.scalar(select(CourtCase).where(CourtCase.provider_case_id == m.HIGH_COURT_CNR))
    assert case.check_frequency == "stopped" and case.stopped_reason == "no_open_notices"
    assert env.client.post(url(n, "/unlink"), json={}).status_code == 409


def test_leave_unlinked_only_from_needs_confirmation(env):
    n = env.notice(court_match_state="linked")
    assert env.client.post(url(n, "/leave-unlinked"), json={}).status_code == 409
    n.court_match_state = "needs_confirmation"
    env.db.flush()
    r = env.client.post(url(n, "/leave-unlinked"), json={"note": "no case yet"})
    assert r.status_code == 200 and r.json()["match"]["state"] == "left_unlinked"


def test_history_and_run_belong_to_this_notices_case(env):
    n = env.notice(court_match_state="none")
    assert env.client.get(url(n, "/history")).status_code == 409
    n, _ = env.linked()
    run = env.client.post(url(n, "/refresh")).json()["run"]
    h = env.client.get(url(n, "/history")).json()
    assert h["total_runs"] == 1 and h["runs"][0]["id"] == run["id"]
    assert env.client.get(url(n, f"/runs/{run['id']}")).status_code == 200
    assert env.client.get(url(n, "/runs/missing")).status_code == 404


# ---- T066: open a court order's real PDF -------------------------------------------------


def _order(env, case, ref="ord-1"):
    """The case's own order row (the mock case already carries ord-1), made a skipped baseline one."""
    from app.notices.court.models import CourtCaseOrder

    o = env.db.scalar(select(CourtCaseOrder).where(CourtCaseOrder.court_case_id == case.id,
                                                   CourtCaseOrder.provider_order_ref == ref))
    if o is None:
        o = CourtCaseOrder(org_id=env.admin.org_id, court_case_id=case.id, provider_order_ref=ref, kind="interim")
        env.db.add(o)
    o.baseline, o.text_state, o.deadline_state, o.text = True, "skipped", "skipped", None
    env.db.flush()
    return o


@pytest.fixture
def docs(env, monkeypatch):
    """Counts provider order calls; the reading job is only recorded, never dispatched."""
    from app.notices.court import orders

    seen = {"calls": [], "queued": []}
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: seen["calls"].append(
        (endpoint, self.purpose)) if endpoint == "order" else None)
    monkeypatch.setattr(orders, "dispatch_job", lambda db, job: seen["queued"].append(job.id))
    env.seen = seen
    return env


def doc_url(n, o, tail=""):
    return url(n, f"/orders/{o.id}/document{tail}")


def test_opening_a_baseline_order_stores_pdf_and_text_and_queues_reading(docs):
    """A skipped (baseline) order has no text; opening it is a person's paid choice, so its text is read too."""
    n, case = docs.linked()
    o = _order(docs, case)
    assert docs.client.get(doc_url(n, o, "/content")).status_code == 404  # nothing fetched yet
    r = docs.client.post(doc_url(n, o))
    assert r.status_code == 200 and r.json()["has_file"] is True and r.json()["text_state"] == "fetched"
    assert docs.seen["calls"] == [("order", "order_document")] and len(docs.seen["queued"]) == 1
    c = docs.client.get(doc_url(n, o, "/content"))
    assert c.status_code == 200 and c.headers["content-type"] == "application/pdf"
    assert c.content.startswith(b"%PDF")
    audit = docs.db.scalar(select(AuditLog).where(AuditLog.action == "court_case.order_document_fetched",
                                                  AuditLog.resource_id == case.id))
    assert audit is not None


def test_a_second_open_does_not_pay_again(docs):
    """The file is kept; a second POST must not call the provider (each call is billed)."""
    n, case = docs.linked()
    o = _order(docs, case)
    docs.client.post(doc_url(n, o))
    assert docs.client.post(doc_url(n, o)).json()["has_file"] is True
    assert len(docs.seen["calls"]) == 1


def test_gate_off_is_409_and_makes_no_call(docs):
    """A closed go-live gate must never reach the provider."""
    n, case = docs.linked()
    o = _order(docs, case)
    docs.mp.setattr(settings, "court_sync_enabled", False)
    r = docs.client.post(doc_url(n, o))
    assert r.status_code == 409 and docs.seen["calls"] == []


def test_another_cases_order_is_404_and_unlinked_notice_is_409(docs):
    """An order of a different case must not be reachable through this notice."""
    from app.notices.court import matching

    n, _case = docs.linked()
    other_case = matching._case_row(docs.db, docs.admin.org_id,
                                    CourtCalls(docs.db, docs.admin.org_id, purpose="link").get_case(m.DISTRICT_CNR))
    o = _order(docs, other_case)
    assert docs.client.post(doc_url(n, o)).status_code == 404
    assert docs.client.get(doc_url(n, o, "/content")).status_code == 404
    assert docs.client.post(doc_url(docs.notice(court_match_state="none"), o)).status_code == 409
    assert docs.seen["calls"] == []


def test_out_of_credit_and_rate_limit_are_plain_409_and_429(docs):
    """Provider refusals become plain messages, with Retry-After on a rate limit."""
    from app.integrations import ecourts as ec

    n, case = docs.linked()
    o = _order(docs, case)
    for exc, status in ((ec.OutOfCredits("x"), 409), (ec.RateLimited("x"), 429)):
        def boom(self, cnr, ref, exc=exc):
            raise exc

        docs.mp.setattr(m.MockCourtProvider, "order_document", boom)
        r = docs.client.post(doc_url(n, o))
        assert r.status_code == status
    assert r.headers["retry-after"] == "30"


def test_order_price_follows_the_plan(monkeypatch):
    """A wrong price here misstates the month's spend."""
    from app.notices.court import provider_calls as pc

    for plan, price in (("payg", 5.25), ("enterprise", 1.75)):
        monkeypatch.setattr(settings, "ecourts_plan", plan)
        assert pc._price("order") == price


def test_hr_user_without_the_notice_gets_404(docs):
    """The content route must hide a notice the viewer cannot see."""
    n, case = docs.linked()
    o = _order(docs, case)
    docs.as_user(docs.person(), HR)
    assert docs.client.get(doc_url(n, o, "/content")).status_code == 404
