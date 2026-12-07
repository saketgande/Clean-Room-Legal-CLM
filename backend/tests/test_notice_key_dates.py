"""Case-file read model (spec 018 A3.11): the seven key dates, who confirmed the case, document dates,
a merged paper notice's id, the review tab, and the retired dashboard / reports routes.

Failure modes guarded: a date standing in for another one (the old 'received today'), a court-found
case claiming a paper date it never had, a person's date shown as the court's, a document date edited
by someone who may not act or on a closed case, a merged paper notice answering 404 instead of its
case file. Service level plus the HTTP harness of test_notice_search_reports; all rolled back."""

from datetime import date

import pytest
from fastapi import HTTPException

from app.core.database import new_uuid, utcnow
from app.notices import schemas as s
from app.notices.court.models import CourtCase, CourtCaseCandidate
from app.notices.models import NoticeCourtFact, NoticeDeadline, NoticeDocument, NoticeEvent
from tests import test_notice_actions as _base
from tests import test_notice_search_reports as _http

env = _base.env
http_env = _http.env
KEYS = ["next_hearing", "previous_hearing", "case_filed", "notice_issued", "notice_received",
        "reply_due", "court_retrieved"]


def _dates(env, n):
    d = env.svc.get_detail(env.admin, n.id)
    assert [k.key for k in d.key_dates] == KEYS
    return d, {k.key: k for k in d.key_dates}


def test_court_found_case_without_paper_leaves_paper_dates_unavailable(env):
    """No 'received today': a case found in the court has no received date until paper arrives."""
    n = env.notice(source="discovery", received_on=None)
    _, k = _dates(env, n)
    assert k["notice_received"].value is None and k["notice_received"].note == "No paper notice yet"
    assert k["notice_issued"].note == "No paper notice yet"
    assert k["next_hearing"].note == "No court case linked" and k["court_retrieved"].at is None


def test_dates_come_from_the_court_record_each_with_its_source(env):
    now = utcnow()
    case = CourtCase(org_id=env.org, provider_case_id=new_uuid()[:16].upper(), is_official_cnr=False,
                     next_hearing_date=date(2026, 12, 20), last_hearing_date=date(2026, 11, 2),
                     filing_date=date(2024, 3, 4), last_success_at=now)
    env.db.add(case)
    env.db.flush()
    n = env.notice(source="discovery", court_case_id=case.id)
    env.db.add(NoticeDeadline(org_id=env.org, notice_id=n.id, kind="order", due_date=date(2026, 12, 30),
                              source_kind="person", source_label="Order of 2 Nov"))
    env.db.add(NoticeDeadline(org_id=env.org, notice_id=n.id, kind="hearing", due_date=date(2026, 12, 1),
                              source_kind="court_record", source_label="Court"))
    env.db.flush()
    d, k = _dates(env, n)
    assert (k["next_hearing"].value, k["next_hearing"].source) == (date(2026, 12, 20), "Court record")
    assert k["previous_hearing"].value == date(2026, 11, 2) and k["case_filed"].value == date(2024, 3, 4)
    assert (k["reply_due"].value, k["reply_due"].source) == (date(2026, 12, 30), "Order of 2 Nov")
    assert k["court_retrieved"].at == now and k["court_retrieved"].source == "eCourtsIndia"
    assert d.court.court_name is None and d.court.case_number is None  # new summary fields exist


def test_next_hearing_typed_by_a_person_is_labelled_as_theirs(env):
    n = env.notice()
    env.db.add(NoticeCourtFact(org_id=env.org, notice_id=n.id, field="next_hearing_date",
                               value="2026-12-24", entered_by_user_id=env.admin.id, entered_at=utcnow()))
    env.db.flush()
    _, k = _dates(env, n)
    assert k["next_hearing"].value == date(2026, 12, 24) and k["next_hearing"].source.startswith("Entered by ")


def test_paper_dates_say_whether_the_reading_or_a_person_gave_them(env):
    n = env.notice(notice_date=date(2026, 6, 1), received_on=date(2026, 6, 5),
                   reading={"notice_date": {"value": "2026-06-01", "confidence": "high"}})
    _, k = _dates(env, n)
    assert k["notice_issued"].source == "Paper notice"
    assert k["notice_received"].source.startswith("Entered by ")  # not what the reading found


def test_identification_is_the_confirmed_candidate_of_this_case_file(env):
    n = env.notice(source="discovery")
    env.db.add(CourtCaseCandidate(
        org_id=env.org, purpose="discovery", provider_case_id=new_uuid()[:16].upper(), status="confirmed",
        decided_by="auto", decided_at=utcnow(), created_notice_id=n.id, score=0.91,
        matched_aliases=["Acme Ltd"], matched_party="ACME LIMITED", our_role="respondent"))
    env.db.flush()
    d, _ = _dates(env, n)
    assert d.identification.decided_by == "auto" and d.identification.score == 0.91
    assert d.identification.matched_aliases == ["Acme Ltd"] and d.identification.decided_by_user is None
    assert _dates(env, env.notice())[0].identification is None


# ---------------------------------------------------------------- document date


def _doc(env, n):
    return env.db.query(NoticeDocument).filter_by(notice_id=n.id).one()


def test_document_date_is_set_cleared_and_recorded(env):
    n = env.with_file()
    doc = _doc(env, n)
    d = env.svc.set_document_date(env.admin, n.id, doc.id, s.DocumentPatch(document_date=date(2026, 3, 3)))
    got = next(x for x in d.documents if x.id == doc.id)
    assert (got.document_date, got.document_date_source) == (date(2026, 3, 3), "person")
    assert "document_date_set" in _base._kinds(env, n) and _base._audited(env, n, "notice.document_date_set") == 1
    ev = env.db.query(NoticeEvent).filter_by(notice_id=n.id, kind="document_date_set").one()
    assert ev.data["document_id"] == doc.id
    d = env.svc.set_document_date(env.admin, n.id, doc.id, s.DocumentPatch(document_date=None))
    assert next(x for x in d.documents if x.id == doc.id).document_date_source is None


def test_document_date_refusals(env):
    n = env.with_file()
    doc = _doc(env, n)
    other = env.with_file(b"another notice text", name="o.txt")
    for args, code in (((n.id, "missing"), 404), ((n.id, _doc(env, other).id), 404)):  # another notice's file
        with pytest.raises(HTTPException) as e:
            env.svc.set_document_date(env.admin, *args, s.DocumentPatch(document_date=date(2026, 1, 1)))
        assert e.value.status_code == code
    n.status, n.closure_reason = "closed", "closed"
    with pytest.raises(HTTPException) as e:
        env.svc.set_document_date(env.admin, n.id, doc.id, s.DocumentPatch(document_date=date(2026, 1, 1)))
    assert e.value.status_code == 409


def test_document_date_needs_the_owner_or_notice_update(env):
    n = env.with_file()
    doc = _doc(env, n)
    stranger = env.person()
    env.perms["value"] = {"notice:assigned", "notice:read"}
    with pytest.raises(HTTPException) as e:
        env.svc.set_document_date(stranger, n.id, doc.id, s.DocumentPatch(document_date=date(2026, 1, 1)))
    assert e.value.status_code == 403


# ---------------------------------------------------------------- merged / summary / routes


def test_a_merged_paper_notice_answers_with_its_case_file(env):
    keep = env.notice(subject="Case file")
    paper = env.notice(subject="Paper", merged_into_id=keep.id, deleted_at=utcnow())
    assert env.svc.get_detail(env.admin, paper.id).id == keep.id
    with pytest.raises(HTTPException) as e:
        env.svc.get_detail(env.admin, new_uuid())
    assert e.value.status_code == 404
    gone = env.notice(subject="Deleted", deleted_at=utcnow())
    with pytest.raises(HTTPException):
        env.svc.get_detail(env.admin, gone.id)


def test_review_tab_counts_found_cases_and_unconfirmed_matches(env):
    base = env.svc.summary(env.admin).tabs.review
    env.notice(court_match_state="needs_confirmation")
    env.db.add(CourtCaseCandidate(org_id=env.org, purpose="discovery", provider_case_id=new_uuid()[:16].upper(),
                                  status="pending", identification="needs_review"))
    env.db.add(CourtCaseCandidate(org_id=env.org, purpose="discovery", provider_case_id=new_uuid()[:16].upper(),
                                  status="pending", identification="identified"))
    env.db.flush()
    assert env.svc.summary(env.admin).tabs.review == base + 2
    env.perms["value"] = {"notice:assigned"}
    assert env.svc.summary(env.admin).tabs.review is None


def test_http_routes_cases_workflows_document_patch_and_retired_paths(http_env):
    http = http_env
    n = http.notice(subject="Via http")
    for path in ("/api/v1/notices/dashboard", "/api/v1/notices/reports"):
        # "dashboard" now falls into /{notice_id}: a plain 404, never a report
        assert http.client.get(path).status_code == 404
    assert http.client.get("/api/v1/notices/cases", params={"state": "bogus"}).status_code == 422
    ok = http.client.get("/api/v1/notices/cases", params={"page_size": 100})
    assert ok.status_code == 200 and {"items", "total", "counts"} <= set(ok.json())
    assert http.client.get("/api/v1/notices/workflows", params={"scope": "all"}).status_code == 200
    detail = http.client.get(f"/api/v1/notices/{n.id}").json()
    assert [k["key"] for k in detail["key_dates"]] == KEYS and detail["identification"] is None
    miss = http.client.patch(f"/api/v1/notices/{n.id}/documents/nope", json={"document_date": "2026-01-01"})
    assert miss.status_code == 404
    bad = http.client.patch(f"/api/v1/notices/{n.id}/documents/nope", json={"document_date": "not a date"})
    assert bad.status_code == 422
    http.who["perms"] = {"notice:assigned"}
    assert http.client.get("/api/v1/notices/summary").json()["tabs"]["review"] is None
