"""Spec 018 A3.8 rows 72-80 (T075): found cases, confirm / reject, thresholds, retired routes.

Failure modes guarded: counts that move with the class filter, a confirm that makes a second case
file or answers 200 for an already decided case, a provider failure leaking as a 500, thresholds
saved with the floor above the automatic level or without an audit row, a paper notice linked to a
case that already has a case file staying a second row, and the retired possible-cases paths still
answering. Drives the real court router on the mock provider; commit -> flush, rolled back at the end.
"""

import pytest
from sqlalchemy import select

from app.auth.models import User
from app.core import deps, org_access
from app.core.config import settings
from app.core.database import SessionLocal, new_uuid
from app.core.models import AuditLog
from app.integrations import _ecourts_mock as m
from app.integrations.ecourts import ProviderDown
from app.main import app
from app.notices import access, routing, workflow
from app.notices.court import identify
from app.notices.court import routes as cr
from app.notices.court.models import CourtCaseCandidate, CourtSyncRun
from app.notices.court.provider_calls import CourtCalls
from app.notices.models import Notice, NoticeCategory
from app.notices.routes import router as _notices  # noqa: F401  (registers the screen guards)
from app.parties.models import LegalEntity

ALL = {"notice:assigned", "notice:read", "notice:create", "notice:update", "admin_panel:access"}
SAMPLE = "Sample Industries Limited"
PARTIES = [{"name": SAMPLE, "role": "petitioner"}, {"name": "Acme Traders Pvt Ltd", "role": "respondent"}]


@pytest.fixture
def env(monkeypatch, client):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    for k, v in (("court_sync_enabled", True), ("mock_ecourts", True), ("ecourts_rate_per_minute", 1000),
                 ("ecourts_rate_per_hour", 100000)):
        monkeypatch.setattr(settings, k, v)
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: None)
    monkeypatch.setattr(routing, "route_notice", lambda *a, **k: None)
    monkeypatch.setattr(workflow, "attach", lambda *a, **k: None)
    perms = {admin.id: set(ALL)}
    who = {"user": admin}
    effective = lambda _db, *, user: perms.get(user.id, set())
    monkeypatch.setattr(access, "viewer_permissions", lambda _db, user: effective(_db, user=user))
    monkeypatch.setattr(org_access, "effective_permission_values", effective)
    app.dependency_overrides[deps.get_current_user] = lambda: who["user"]
    app.dependency_overrides[deps.get_db] = lambda: db
    allow = {"edit": True}

    def _edit():
        if not allow["edit"]:
            from fastapi import HTTPException

            raise HTTPException(403, "no")

    app.dependency_overrides[cr._VIEW] = lambda: None
    app.dependency_overrides[cr._EDIT] = _edit
    entity = LegalEntity(org_id=admin.org_id, name=SAMPLE, aliases=[], active=True)
    cat = NoticeCategory(org_id=admin.org_id, key=f"k{new_uuid()[:8]}", name=f"Cat {new_uuid()[:8]}")
    db.add_all([entity, cat])
    db.flush()
    monkeypatch.setattr(identify, "pick_category_sync",
                        lambda db_, cand, *, user_id, acts=None: (cat.id, "A civil suit.", "call-1"))

    class E:
        pass

    e = E()

    def cand(cnr=m.DISTRICT_CNR, **kw):
        row = dict(org_id=admin.org_id, purpose="discovery", legal_entity_id=entity.id, provider_case_id=cnr,
                   court_level="DC", court_name="District Court, Delhi", case_number="CS/1234/2024",
                   case_type="CS", filing_year=2024, parties=PARTIES, matched_party=SAMPLE,
                   matched_name=SAMPLE, matched_aliases=[SAMPLE], status="pending", score=0.95,
                   identification="identified", case_status="Pending", our_role="petitioner")
        c = CourtCaseCandidate(**{**row, **kw})
        db.add(c)
        db.flush()
        return c

    def person(perms_):
        u = User(org_id=admin.org_id, email=f"{new_uuid()}@t.example", full_name="Hr Person",
                 hashed_password="x", status="active")
        db.add(u)
        db.flush()
        perms[u.id] = set(perms_)
        who["user"] = u
        return u

    e.__dict__.update(db=db, admin=admin, entity=entity, cat=cat, cand=cand, client=client, person=person,
                      allow=allow, mp=monkeypatch)
    yield e
    db.rollback()
    db.close()
    app.dependency_overrides.clear()


def test_list_filters_counts_ignore_the_class_and_run_needs_an_entity(env):
    env.cand(m.DISTRICT_CNR, identification="identified", score=0.95)
    env.cand(m.HIGH_COURT_CNR, identification="needs_review", score=0.6, status="rejected")
    body = env.client.get("/api/v1/notices/discovery", params={"legal_entity_id": env.entity.id,
                                                              "identification": "identified"}).json()
    assert body["total"] == 1 and body["items"][0]["provider_case_id"] == m.DISTRICT_CNR
    assert body["counts"] == {"total": 2, "identified": 1, "needs_review": 1, "unlikely": 0}
    assert body["thresholds"] == {"auto_min": 0.85, "review_min": 0.5} and body["run"] is None
    pend = env.client.get("/api/v1/notices/discovery", params={"decision": "pending"}).json()
    assert [i["status"] for i in pend["items"]] == ["pending"]
    assert env.client.get("/api/v1/notices/discovery", params={"identification": "bogus"}).status_code == 422


def test_case_detail_404_for_unknown(env):
    c = env.cand()
    r = env.client.get(f"/api/v1/notices/discovery/{c.id}").json()
    assert r["title"] and r["identification"] == "identified" and r["workflow_started"] is False
    assert env.client.get("/api/v1/notices/discovery/nope").status_code == 404


def test_confirm_opens_one_case_file_then_409(env):
    c = env.cand()
    r = env.client.post(f"/api/v1/notices/discovery/{c.id}/confirm", json={"reason": "ours"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["candidate"]["status"] == "confirmed" and body["candidate"]["decided_by"] == "person"
    assert body["candidate"]["notice_id"] == body["notice_id"]
    n = env.db.get(Notice, body["notice_id"])
    assert n.category_id == env.cat.id and n.source == "discovery"
    assert not env.db.scalars(select(CourtSyncRun).where(CourtSyncRun.trigger == "link")).all()
    again = env.client.post(f"/api/v1/notices/discovery/{c.id}/confirm", json={})
    assert again.status_code == 409 and again.json()["detail"] == "This case has already been decided."
    assert env.db.scalar(select(AuditLog.id).where(AuditLog.action == "court_identification.confirmed",
                                                   AuditLog.resource_id == c.id))


def test_confirm_maps_gate_provider_and_permission_failures(env):
    c = env.cand()
    env.mp.setattr(settings, "court_sync_enabled", False)
    env.mp.setattr(settings, "mock_ecourts", False)
    assert env.client.post(f"/api/v1/notices/discovery/{c.id}/confirm").status_code == 409
    env.mp.setattr(settings, "court_sync_enabled", True)
    env.mp.setattr(settings, "mock_ecourts", True)

    def down(self, cnr):
        raise ProviderDown("down")

    env.mp.setattr(CourtCalls, "get_case", down)
    r = env.client.post(f"/api/v1/notices/discovery/{c.id}/confirm")
    assert r.status_code == 502 and env.db.get(CourtCaseCandidate, c.id).status == "pending"
    env.allow["edit"] = False
    assert env.client.post(f"/api/v1/notices/discovery/{c.id}/confirm").status_code == 403
    env.allow["edit"] = True
    env.person({"notice:read"})  # no notice:update
    assert env.client.post(f"/api/v1/notices/discovery/{c.id}/confirm").status_code == 403
    assert env.client.post(f"/api/v1/notices/discovery/{c.id}/reject").status_code == 403


def test_reject_audits_and_a_second_decision_is_409(env):
    c = env.cand(identification="needs_review", score=0.6)
    r = env.client.post(f"/api/v1/notices/discovery/{c.id}/reject", json={"reason": "not us"})
    assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["decision_reason"] == "not us"
    assert env.db.scalar(select(AuditLog.id).where(AuditLog.action == "court_identification.rejected",
                                                   AuditLog.resource_id == c.id))
    assert env.client.post(f"/api/v1/notices/discovery/{c.id}/reject").status_code == 409
    assert env.client.post("/api/v1/notices/discovery/nope/reject").status_code == 404


def test_another_orgs_candidate_is_404(env):
    c = env.cand()
    c.org_id = "other-org"
    env.db.flush()
    assert env.client.get(f"/api/v1/notices/discovery/{c.id}").status_code == 404
    assert env.client.post(f"/api/v1/notices/discovery/{c.id}/confirm").status_code == 404


def test_thresholds_preview_patch_and_audit(env):
    r = env.client.get("/api/v1/notices/court/identification").json()
    assert (r["auto_min"], r["review_min"]) == (0.85, 0.5) and r["validation"]["labelled"] == 0
    p = env.client.get("/api/v1/notices/court/identification", params={"auto_min": 0.9}).json()
    assert p["auto_min"] == 0.9 and p["review_min"] == 0.5
    assert env.client.get("/api/v1/notices/court/identification", params={"review_min": 0.95}).status_code == 422
    assert env.client.get("/api/v1/notices/court/identification", params={"auto_min": 2}).status_code == 422
    bad = env.client.patch("/api/v1/notices/court/identification", json={"auto_min": 0.5, "review_min": 0.5})
    assert bad.status_code == 422
    ok = env.client.patch("/api/v1/notices/court/identification", json={"auto_min": 0.9, "review_min": 0.4})
    assert ok.status_code == 200 and ok.json()["auto_min"] == 0.9
    assert env.client.get("/api/v1/notices/court/identification").json()["review_min"] == 0.4
    assert env.db.scalar(select(AuditLog.id).where(AuditLog.action == "court_identification.thresholds_updated"))
    env.person({"notice:read", "notice:update"})
    assert env.client.patch("/api/v1/notices/court/identification",
                            json={"auto_min": 0.9, "review_min": 0.4}).status_code == 403


def test_entity_search_start_shapes_and_retired_paths(env):
    env.mp.setattr("app.notices.entities.discovery.start", lambda *a, **k: (_Job(), True))
    env.mp.setattr("app.notices.entities.discovery.run_view", lambda job: _run(env.entity.id))
    r = env.client.post(f"/api/v1/notices/entities/{env.entity.id}/search")
    assert r.status_code == 202 and r.json()["started"] is True
    env.mp.setattr("app.notices.entities.discovery.start", lambda *a, **k: (_Job(), False))
    r = env.client.post(f"/api/v1/notices/entities/{env.entity.id}/search")
    assert r.status_code == 200 and r.json()["started"] is False
    assert env.client.post("/api/v1/notices/entities/nope/search").status_code == 404
    c = env.cand()
    for method, path in (("get", "/api/v1/notices/court/possible-cases"),
                         ("post", f"/api/v1/notices/court/possible-cases/{c.id}/accept"),
                         ("post", f"/api/v1/notices/court/possible-cases/{c.id}/dismiss")):
        assert getattr(env.client, method)(path).status_code in (404, 405)


def test_linking_a_paper_notice_to_a_case_with_a_case_file_merges_it(env):
    c = env.cand()
    case_file_id = env.client.post(f"/api/v1/notices/discovery/{c.id}/confirm").json()["notice_id"]
    paper = Notice(org_id=env.admin.org_id, direction="received", source="upload", review_state="passed",
                   status="open", owner_user_id=env.admin.id, court_match_state="needs_confirmation")
    env.db.add(paper)
    env.db.flush()
    r = env.client.post(f"/api/v1/notices/{paper.id}/court/search", json={"cnr": m.DISTRICT_CNR})
    assert r.status_code == 200, r.text
    cand_id = r.json()[0]["id"]
    r = env.client.post(f"/api/v1/notices/{paper.id}/court/link", json={"candidate_id": cand_id})
    assert r.status_code == 200, r.text
    assert r.json()["notice_id"] == case_file_id and r.json()["last_run"] is None
    env.db.refresh(paper)
    assert paper.merged_into_id == case_file_id and paper.deleted_at is not None


class _Job:
    id = "job-1"


def _run(entity_id):
    from datetime import UTC, datetime

    from app.notices import schemas as s

    return s.DiscoveryRun(id="job-1", legal_entity_id=entity_id, status="queued", all_years=True,
                          started_at=datetime.now(UTC), finished_at=None, names=[], searches=0, cost_inr=0,
                          results=0, distinct=0, duplicates_merged=0, new_cases=0, already_on_file=0,
                          identified=0, needs_review=0, unlikely=0, failure_reason=None)
