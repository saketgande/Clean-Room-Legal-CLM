"""Spec 018 A3.7 (T074): a paper notice and the court's case file are ONE case file.

Failure modes guarded: a second live notice for one case, paper documents / deadlines left on
a hidden row, the court record's empty fields filled with nothing while the paper's dates are
dropped, a paper value overwriting what the case file already has, and a read notice's date
not reaching its original document.
"""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.contract_files.models import StorageObject
from app.core.config import settings
from app.core.database import new_uuid, utcnow
from app.integrations import _ecourts_mock as m
from app.notices import case_files, reading, routing, workflow
from app.notices.court import matching
from app.notices.court.models import CourtCase
from app.notices.court.provider_calls import CourtCalls
from app.notices.models import Notice, NoticeDeadline, NoticeDocument, NoticeEvent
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
    monkeypatch.setattr(CourtCalls, "_record", lambda self, endpoint, **kw: None)
    monkeypatch.setattr(routing, "route_notice", lambda db, n, actor_user_id: None)
    monkeypatch.setattr(workflow, "attach", lambda db, n, actor_user_id=None: None)
    org = user.org_id
    entity = LegalEntity(org_id=org, name=SAMPLE, aliases=[], active=True)
    db_session.add(entity)
    db_session.flush()
    case = matching._case_row(db_session, org, CourtCalls(db_session, org, purpose="link").get_case(m.DISTRICT_CNR))

    def notice(**kw):
        n = Notice(**{"org_id": org, "direction": "received", "source": "upload", "review_state": "needs_review",
                      "legal_entity_id": entity.id, **kw})
        db_session.add(n)
        db_session.flush()
        db_session.refresh(n)
        return n

    def doc(n, role="original", **kw):
        obj = StorageObject(org_id=org, storage_key=f"t/{new_uuid()}", filename="n.pdf", mime_type="application/pdf",
                            size_bytes=1, sha256_hash=new_uuid().replace("-", "") * 2)
        db_session.add(obj)
        db_session.flush()
        d = NoticeDocument(org_id=org, notice_id=n.id, storage_object_id=obj.id, filename="n.pdf",
                           mime_type="application/pdf", size_bytes=1, sha256=obj.sha256_hash, role=role, **kw)
        db_session.add(d)
        db_session.flush()
        return d

    def deadline(n, kind="notice"):
        d = NoticeDeadline(org_id=org, notice_id=n.id, kind=kind, due_date=date(2026, 12, 20),
                           source_kind="person", source_label="Entered by a person", entered_by_user_id=user.id)
        db_session.add(d)
        db_session.flush()
        return d

    return SimpleNamespace(db=db_session, org=org, user=user, entity=entity, case=case, notice=notice,
                           doc=doc, deadline=deadline, monkeypatch=monkeypatch)


def _kinds(env, n):
    return [e.kind for e in env.db.scalars(select(NoticeEvent).where(NoticeEvent.notice_id == n.id))]


def test_paper_merges_into_the_case_file_moving_files_and_deadlines_and_copying_only_nulls(env):
    file_ = env.notice(source="discovery", court_case_id=env.case.id, court_match_state="linked",
                       court_name="Court on record", counterparty_name=None)
    paper = env.notice(received_on=date(2026, 11, 28), received_via="post", notice_date=date(2026, 11, 20),
                       court_name="Court on paper", counterparty_name="Acme Traders", summary="A demand.")
    d = env.doc(paper)
    live, hearing = env.deadline(paper), env.deadline(paper, kind="hearing")
    case_files.attach_paper(env.db, paper, file_, actor_user_id=env.user.id)
    assert env.db.get(NoticeDocument, d.id).notice_id == file_.id
    assert env.db.get(NoticeDeadline, live.id).notice_id == file_.id
    assert env.db.get(NoticeDeadline, hearing.id).notice_id == paper.id  # only notice / person kinds move
    assert (file_.received_on, file_.received_via, file_.notice_date) == (date(2026, 11, 28), "post", date(2026, 11, 20))
    assert file_.counterparty_name == "Acme Traders" and file_.summary == "A demand."
    assert file_.court_name == "Court on record"  # a value the case file has is never overwritten
    assert paper.deleted_at is not None and paper.merged_into_id == file_.id
    assert "paper_attached" in _kinds(env, file_) and "merged" in _kinds(env, paper)
    assert len(env.db.scalars(select(Notice).where(
        Notice.court_case_id == env.case.id, Notice.deleted_at.is_(None))).all()) == 1


def test_court_match_on_a_case_that_has_a_case_file_merges_instead_of_a_second_row(env):
    file_ = env.notice(source="discovery", court_case_id=env.case.id, court_match_state="linked")
    paper = env.notice(printed_cnr=m.DISTRICT_CNR, court_match_state="queued", court_match_queued_at=utcnow(),
                       review_state="matching")
    env.doc(paper)
    state = matching.run_match(env.db, CourtCalls(env.db, env.org, purpose="match", notice_id=paper.id), paper)
    assert state == "linked" and paper.merged_into_id == file_.id and paper.deleted_at is not None
    assert env.db.scalars(select(NoticeDocument).where(NoticeDocument.notice_id == file_.id)).all()


def test_court_match_on_a_case_without_a_case_file_makes_the_paper_the_case_file(env):
    paper = env.notice(printed_cnr=m.HIGH_COURT_CNR, court_match_state="queued", court_match_queued_at=utcnow(),
                       review_state="matching")
    state = matching.run_match(env.db, CourtCalls(env.db, env.org, purpose="match", notice_id=paper.id), paper)
    assert state == "linked" and paper.court_case_id and paper.deleted_at is None and paper.merged_into_id is None
    assert case_files.case_file_for(env.db, env.org, paper.court_case_id).id == paper.id
    assert env.db.scalar(select(CourtCase.id).where(CourtCase.id == paper.court_case_id))


def test_reading_sets_the_originals_document_date_but_never_a_persons(env):
    n = env.notice()
    original, person_set = env.doc(n), env.doc(n, document_date=date(2020, 1, 1), document_date_source="person")
    attachment = env.doc(n, role="attachment")
    rd = {k: {"value": None} for k in ("category_key", "addressed_to", "counterparty_name", "court_name",
                                         "court_level", "case_number", "case_type", "case_year",
                                         "printed_cnr", "parties", "summary")}
    rd["notice_date"] = {"value": (date.today() - timedelta(days=3)).isoformat()}
    reading._apply_to_columns(env.db, n, rd, {})
    env.db.flush()
    assert (original.document_date, original.document_date_source) == (date.today() - timedelta(days=3), "reading")
    assert person_set.document_date == date(2020, 1, 1) and person_set.document_date_source == "person"
    assert attachment.document_date is None
