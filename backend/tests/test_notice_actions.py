"""What a person can do with a notice (spec 018, AC-028..035, AC-039, FR-021, FR-029..047).

Service-level, on the test database inside one rolled-back transaction (commit swapped
for flush), with stored bytes in a temp folder. Permissions are patched where a test is
about who may act.
"""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.database import new_uuid, utcnow
from app.integrations.storage import StorageService
from app.notices import access, deadlines, reading
from app.notices import schemas as s
from app.notices.models import (
    Notice,
    NoticeCategory,
    NoticeDeadline,
    NoticeDocument,
    NoticeEvent,
    NoticeRoutingRule,
)
from app.notices.registration import IncomingFile, register_notice
from app.notices.service import NoticesService

ALL = {"notice:assigned", "notice:read", "notice:create", "notice:update", "admin_panel:access"}


@pytest.fixture
def env(db_session, monkeypatch, tmp_path):
    import app.models  # noqa: F401
    from app.auth.models import User
    from app.intake.models import IntakeTeam, IntakeTeamMember

    admin = db_session.query(User).filter(User.org_id.is_not(None)).first()
    if admin is None:
        pytest.skip("no user in the test database")
    commits = []
    monkeypatch.setattr(db_session, "commit", lambda: (commits.append(1), db_session.flush())[1])
    store = StorageService(root=tmp_path)
    monkeypatch.setattr("app.notices.service.storage_service", store)
    org = admin.org_id
    perms = {"value": set(ALL)}
    monkeypatch.setattr(access, "viewer_permissions", lambda db, user: perms["value"])

    def person(status="active"):
        u = User(org_id=org, email=f"{new_uuid()}@t.example", full_name="Test Person",
                 hashed_password="x", status=status)
        db_session.add(u)
        db_session.flush()
        return u

    def notice(**kw):
        n = Notice(**{"org_id": org, "direction": "received", "source": "upload", "review_state": "passed",
                      "status": "open", "subject": "Demand for payment", **kw})
        db_session.add(n)
        db_session.flush()
        return n

    def with_file(content=b"Please pay within 15 days of receipt.", name="n.txt", **kw):
        n = register_notice(
            db_session, org_id=org, actor_user_id=admin.id, direction="received", source="upload",
            files=[IncomingFile(name, "text/plain", content, "original")], review_state="passed",
            storage=store, fields=kw)
        return n

    def team(members, *, default=False):
        t = IntakeTeam(org_id=org, key=f"t-{new_uuid()[:8]}", name=f"T {new_uuid()[:6]}",
                       strategy="round_robin", is_default_intake=default)
        db_session.add(t)
        db_session.flush()
        for u in members:
            db_session.add(IntakeTeamMember(org_id=org, team_id=t.id, user_id=u.id))
        db_session.flush()
        return t

    def entity_and_category():
        from app.parties.models import LegalEntity

        tag = new_uuid()[:8]
        ent = LegalEntity(org_id=org, name=f"Entity {tag}")
        cat = NoticeCategory(org_id=org, key=f"k{tag}", name=f"Category {tag}")
        db_session.add_all([ent, cat])
        db_session.flush()
        return ent, cat

    for t in db_session.query(IntakeTeam).filter(IntakeTeam.org_id == org, IntakeTeam.is_default_intake.is_(True)):
        t.is_default_intake = False
    db_session.flush()
    return SimpleNamespace(db=db_session, org=org, admin=admin, svc=NoticesService(db_session),
                           person=person, notice=notice, entity_and_category=entity_and_category, with_file=with_file, team=team, perms=perms,
                           commits=commits)


def _kinds(env, n):
    return [e.kind for e in env.db.query(NoticeEvent).filter_by(notice_id=n.id).order_by(NoticeEvent.created_at)]


def _audited(env, n, action):
    from app.core.audit import AuditLog

    return env.db.query(AuditLog).filter_by(resource_id=n.id, action=action).count()


# --- acknowledge / reassign ----------------------------------------------------

def test_acknowledge_moves_open_to_acknowledged_once_and_keeps_a_draft_a_draft(env):
    """FR-023: acknowledging is an explicit act; the second press and a notice with no
    owner are refused, and a draft is not made 'acknowledged' before it is sent."""
    owner = env.admin
    n = env.notice(owner_user_id=owner.id)
    d = env.svc.acknowledge(env.admin, n.id, channel="api")
    assert d.status == "acknowledged" and d.ack.channel == "api" and d.acknowledged
    with pytest.raises(HTTPException) as e:
        env.svc.acknowledge(env.admin, n.id)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        env.svc.acknowledge(env.admin, env.notice().id)
    assert e.value.status_code == 409 and "no owner" in e.value.detail
    draft = env.notice(owner_user_id=owner.id, status="draft", direction="sent")
    assert env.svc.acknowledge(env.admin, draft.id).status == "draft"


def test_reassign_resets_acknowledgement_alerts_the_new_owner_and_records_from_to(env):
    """AC-034: the new owner is alerted and the timeline says who, from and to."""
    from app.notifications.models import Notification

    old, new = env.admin, env.person()
    n = env.notice(owner_user_id=old.id, status="acknowledged", acknowledged_at=utcnow())
    d = env.svc.reassign(env.admin, n.id, s.ReassignRequest(owner_user_id=new.id, reason="cover"))
    assert d.owner.id == new.id and d.status == "open" and not d.acknowledged
    ev = next(e for e in d.events if e.kind == "reassigned")
    assert ev.data["from"] == old.id and ev.data["to"] == new.id and ev.actor.id == env.admin.id
    assert env.db.query(Notification).filter_by(user_id=new.id).count() >= 1
    for bad, code in ((new.id, 422), (env.person("deactivated").id, 422), (new_uuid(), 404)):
        with pytest.raises(HTTPException) as e:
            env.svc.reassign(env.admin, n.id, s.ReassignRequest(owner_user_id=bad))
        assert e.value.status_code == code


def test_a_stranger_cannot_act_and_cannot_even_see_the_notice(env):
    """403 for someone who sees it but is neither owner nor legal team; 404 when invisible."""
    n = env.notice(owner_user_id=env.person().id)
    env.perms["value"] = {"notice:assigned", "notice:read"}
    with pytest.raises(HTTPException) as e:
        env.svc.close(env.admin, n.id, s.NoteRequest())
    assert e.value.status_code == 403 and e.value.detail == access.NOT_OWNER
    env.perms["value"] = {"notice:assigned"}
    with pytest.raises(HTTPException) as e:
        env.svc.close(env.admin, n.id, s.NoteRequest())
    assert e.value.status_code == 404


# --- patch / allowed actions -----------------------------------------------------

def test_patch_records_before_and_after_marks_priority_as_a_persons_and_recounts(env):
    n = env.notice(owner_user_id=env.admin.id, received_on=date(2026, 11, 1))
    facts = s.DeadlineFactsIn(stated=True, period_count=15, period_unit="days", runs_from="receipt",
                              quote="within 15 days of receipt").model_dump(mode="json")
    deadlines.apply_notice_deadline(env.db, n, facts, actor_user_id=None)
    first = deadlines.next_deadline(n)
    d = env.svc.patch(env.admin, n.id, s.NoticePatch(priority="Low", subject="New subject",
                                                      received_on=date(2026, 11, 10)))
    assert d.priority == "Low" and d.priority_set_by == "person" and d.subject == "New subject"
    edit = next(e for e in d.events if e.kind == "edited")
    assert edit.body.startswith("Edited") and _audited(env, n, "notice.edited") == 1
    assert d.next_deadline.due_date == date(2026, 11, 25) != first.due_date
    assert d.next_deadline.needs_confirmation  # a changed anchor must be confirmed again


def test_patch_on_a_closed_notice_is_409(env):
    n = env.notice(owner_user_id=env.admin.id)
    env.svc.close(env.admin, n.id, s.NoteRequest())
    with pytest.raises(HTTPException) as e:
        env.svc.patch(env.admin, n.id, s.NoticePatch(subject="x"))
    assert e.value.status_code == 409


def test_allowed_actions_follow_state_and_permission(env):
    """FR-099/FR-103: the server says what is enabled; an owner without notice:update
    gets act buttons but not review, legal hold or delete."""
    n = env.notice(owner_user_id=env.admin.id, review_state="needs_review")
    full = env.svc.get_detail(env.admin, n.id).allowed_actions
    assert {"review", "acknowledge", "legal_hold", "delete", "close"} <= set(full)
    assert "mark_sent" not in full and "clear_duplicate" not in full
    env.perms["value"] = {"notice:assigned"}
    owner = env.svc.get_detail(env.admin, n.id).allowed_actions
    assert "acknowledge" in owner and "close" in owner
    assert not {"review", "legal_hold", "delete", "clear_duplicate", "read_again"} & set(owner)
    env.perms["value"] = set(ALL)
    env.svc.close(env.admin, n.id, s.NoteRequest())
    done = env.svc.get_detail(env.admin, n.id).allowed_actions
    assert "close" not in done and "edit" not in done and "delete" in done


# --- reply, response, escalate ---------------------------------------------------

def test_draft_reply_is_stored_for_editing_and_nothing_is_sent(env):
    """AC-028 / FR-035: the draft sits on the notice; status is untouched and no email
    row is written for it."""
    from app.notifications.models import Notification

    n = env.notice(owner_user_id=env.admin.id, case_number="CS 1/2026")
    before = env.db.query(Notification).count()
    d = env.svc.draft_reply(env.admin, n.id)
    assert d.draft_reply.startswith("Dear Sirs") and d.draft_reply_generated is False
    assert d.status == "open" and "reply_drafted" in _kinds(env, n)
    assert env.db.query(Notification).count() == before
    assert "Your reference: CS 1/2026" in d.draft_reply


def test_draft_reply_releases_the_locks_before_the_model_call(env, monkeypatch):
    """A commit before the slow AI call keeps the audit advisory lock from being held
    across it (repo rule)."""
    n = env.notice(owner_user_id=env.admin.id)
    seen = []
    from app.notices import drafting

    def fake(db, **kw):
        seen.append(len(env.commits))
        return {"draft": "hello", "generated": True}

    monkeypatch.setattr(drafting, "draft_notice_response", fake)
    start = len(env.commits)
    env.svc.draft_reply(env.admin, n.id)
    assert seen == [start + 1]


def test_record_response_moves_to_responded_and_reminders_stop(env):
    """AC-029 / AC-027 / FR-034: responded; a draft or closed notice refuses; the daily
    reminder sweep no longer chases it."""
    n = env.notice(owner_user_id=env.admin.id)
    env.db.add(NoticeDeadline(org_id=env.org, notice_id=n.id, kind="person", title="reply",
                              due_date=utcnow().date() + timedelta(days=2), source_kind="person",
                              source_label="Entered by me"))
    env.db.flush()
    d = env.svc.record_response(env.admin, n.id, s.ResponseRecord(summary="Sent our reply",
                                                                   responded_on=date(2026, 11, 20)))
    assert d.status == "responded" and d.response_summary == "Sent our reply"
    assert d.responded_by.id == env.admin.id
    deadlines.run_deadline_reminders(env.db)  # the sweep spans the whole database
    row = env.db.query(NoticeDeadline).filter_by(notice_id=n.id).one()
    assert row.last_reminder_stage is None  # never chased after the response
    draft = env.notice(owner_user_id=env.admin.id, status="draft", direction="sent")
    with pytest.raises(HTTPException) as e:
        env.svc.record_response(env.admin, draft.id, s.ResponseRecord(summary="x", responded_on=date.today()))
    assert e.value.status_code == 409


def test_escalate_opens_a_linked_request_once(env):
    """AC-030 / FR-037: a request exists, is reachable from the notice, status Escalated;
    a second escalation and an escalated draft are 409."""
    from app.intake.models import IntakeRequest

    n = env.notice(owner_user_id=env.admin.id, summary="They want money", priority="High")
    d = env.svc.escalate(env.admin, n.id, s.EscalateRequest(reason="Needs outside counsel"))
    assert d.status == "escalated" and d.intake_request.ref.startswith("REQ")
    req = env.db.get(IntakeRequest, d.intake_request.id)
    assert n.ref in req.subject and "Needs outside counsel" in req.description
    with pytest.raises(HTTPException) as e:
        env.svc.escalate(env.admin, n.id, s.EscalateRequest(reason="again"))
    assert e.value.status_code == 409
    draft = env.notice(owner_user_id=env.admin.id, status="draft", direction="sent")
    with pytest.raises(HTTPException) as e:
        env.svc.escalate(env.admin, draft.id, s.EscalateRequest(reason="why not"))
    assert e.value.status_code == 409


# --- closing ---------------------------------------------------------------------

def test_not_ours_needs_a_reason_closes_and_keeps_the_original_file(env):
    """AC-031 / FR-038: refused without a reason; with one it is closed, out of the open
    tab and the file can still be opened."""
    n = env.with_file(owner_user_id=env.admin.id)
    with pytest.raises(HTTPException) as e:
        env.svc.not_ours(env.admin, n.id, s.ReasonRequest.model_construct(reason="   "))
    assert e.value.status_code == 422
    d = env.svc.not_ours(env.admin, n.id, s.ReasonRequest(reason="Addressed to another group"))
    assert d.status == "closed" and d.closure_reason == "not_ours"
    assert d.closure_note == "Addressed to another group" and d.closed_by.id == env.admin.id
    ids = [r.id for r in env.svc.list_notices(env.admin, s.NoticeListParams(tab="open")).items]
    assert n.id not in ids
    content, mime, name = env.svc.document_content(env.admin, n.id, d.documents[0].id)
    assert content.startswith(b"Please pay") and mime == "text/plain" and name == "n.txt"


def test_close_stamps_the_date_once_and_a_second_close_is_409(env):
    """AC-033 / FR-040: the original closure date is never overwritten."""
    n = env.notice(owner_user_id=env.admin.id)
    first = env.svc.close(env.admin, n.id, s.NoteRequest(note="done"))
    stamp = first.closed_at
    assert first.status == "closed" and first.closure_reason == "closed" and stamp is not None
    with pytest.raises(HTTPException) as e:
        env.svc.close(env.admin, n.id, s.NoteRequest())
    assert e.value.status_code == 409 and e.value.detail == "This notice is already closed."
    assert env.svc.get_detail(env.admin, n.id).closed_at == stamp


def test_move_to_intake_files_a_request_with_the_text_and_files_and_closes(env):
    """AC-032 / FR-039: a request with the notice's words, the closure reason is
    moved_to_intake, and the notice keeps its own file."""
    from app.intake.models import IntakeRequest

    n = env.with_file(owner_user_id=env.admin.id, summary="Not really a notice")
    doc = env.db.query(NoticeDocument).filter_by(notice_id=n.id).one()
    doc.extracted_text = "WORDS " * 3000  # 18,000 chars: the excerpt must be capped
    env.db.flush()
    d = env.svc.move_to_intake(env.admin, n.id, s.NoteRequest(note="wrongly filed"))
    assert d.status == "closed" and d.closure_reason == "moved_to_intake"
    req = env.db.get(IntakeRequest, d.intake_request.id)
    assert "Not really a notice" in req.description and "WORDS" in req.description
    assert len(req.description) < 9000
    assert env.svc.document_content(env.admin, n.id, d.documents[0].id)[0]


# --- outgoing ---------------------------------------------------------------------

def test_outgoing_notice_is_a_draft_routed_to_the_next_member_not_the_filer_then_sent(env):
    """AC-035 / FR-043: Draft + sent direction, owned by someone other than the filer, who
    is alerted and must acknowledge; the reply deadline is on it; mark sent -> Open."""
    from app.notifications.models import Notification

    other = env.person()
    t = env.team([env.admin, other])
    env.db.add(NoticeRoutingRule(org_id=env.org, name="r", team_id=t.id, ack_limit_minutes=60,
                                 priority="High"))
    ent, cat = env.entity_and_category()
    d = env.svc.create_outgoing(env.admin, s.NoticeOutgoingCreate(
        subject="Termination notice", counterparty_name="Acme", legal_entity_id=ent.id,
        category_id=cat.id, reply_deadline=s.DeadlineEntry(due_date=utcnow().date() + timedelta(days=5),
                                                           title="Their reply")))
    assert d.direction == "sent" and d.status == "draft"
    assert d.owner.id == other.id and d.owner.id != env.admin.id
    assert env.db.query(Notification).filter_by(user_id=other.id).count() >= 1
    assert d.ack.due_at is not None and d.next_deadline.kind == "person"
    with pytest.raises(HTTPException) as e:  # a received notice cannot be "sent"
        env.svc.mark_sent(env.admin, env.notice(owner_user_id=env.admin.id).id, s.MarkSentRequest(sent_on=date.today()))
    assert e.value.status_code == 409
    sent = env.svc.mark_sent(env.admin, d.id, s.MarkSentRequest(sent_on=date.today()))
    assert sent.status == "open"


# --- duplicate, hold, delete ----------------------------------------------------

def test_clear_duplicate_only_when_flagged(env):
    first = env.notice()
    n = env.notice(possible_duplicate_of_id=first.id)
    assert env.svc.clear_duplicate(env.admin, n.id).possible_duplicate_of is None
    with pytest.raises(HTTPException) as e:
        env.svc.clear_duplicate(env.admin, n.id)
    assert e.value.status_code == 409 and _audited(env, n, "notice.duplicate_cleared") == 1


def test_legal_hold_blocks_delete_and_the_refusal_is_committed_with_its_audit_row(env):
    """AC-039 / FR-047: refused with 409; the audit row was committed BEFORE the error
    (the request's own rollback must not erase it); lifting the hold allows a soft delete."""
    n = env.notice()
    assert env.svc.set_legal_hold(env.admin, n.id, s.LegalHoldRequest(on=True)).legal_hold
    start = len(env.commits)
    with pytest.raises(HTTPException) as e:
        env.svc.delete(env.admin, n.id)
    assert e.value.status_code == 409 and "legal hold" in e.value.detail
    assert len(env.commits) == start + 1 and _audited(env, n, "notice.delete_refused") == 1
    assert env.db.get(Notice, n.id).deleted_at is None
    env.svc.set_legal_hold(env.admin, n.id, s.LegalHoldRequest(on=False))
    env.svc.delete(env.admin, n.id)
    assert env.db.get(Notice, n.id).deleted_at is not None
    with pytest.raises(HTTPException) as e:
        env.svc.get_detail(env.admin, n.id)
    assert e.value.status_code == 404


def test_closed_notices_are_never_removed_by_closing(env):
    n = env.notice(owner_user_id=env.admin.id)
    env.svc.close(env.admin, n.id, s.NoteRequest())
    assert env.db.get(Notice, n.id).deleted_at is None


# --- documents ------------------------------------------------------------------

def test_document_content_is_audited_per_view_and_download_and_scoped_to_the_notice(env):
    n, other = env.with_file(owner_user_id=env.admin.id), env.with_file(content=b"other file", name="o.txt")
    doc = env.svc.get_detail(env.admin, n.id).documents[0]
    env.svc.document_content(env.admin, n.id, doc.id)
    env.svc.document_content(env.admin, n.id, doc.id, download=True)
    assert _audited(env, n, "notice.document.viewed") == 1 and _audited(env, n, "notice.document.downloaded") == 1
    assert {"document_viewed", "document_downloaded"} <= set(_kinds(env, n))
    odoc = env.svc.get_detail(env.admin, other.id).documents[0]
    with pytest.raises(HTTPException) as e:  # another notice's document id under this notice
        env.svc.document_content(env.admin, n.id, odoc.id)
    assert e.value.status_code == 404


def test_attach_document_adds_a_file_and_refuses_a_closed_notice(env):
    n = env.notice(owner_user_id=env.admin.id)
    d = env.svc.attach_document(env.admin, n.id, IncomingFile("more.txt", "text/plain", b"extra", "attachment"))
    assert [x.filename for x in d.documents] == ["more.txt"] and "document_added" in _kinds(env, n)
    env.svc.close(env.admin, n.id, s.NoteRequest())
    with pytest.raises(HTTPException) as e:
        env.svc.attach_document(env.admin, n.id, IncomingFile("x.txt", "text/plain", b"x", "attachment"))
    assert e.value.status_code == 409


# --- review / read again -----------------------------------------------------------

def test_review_confirm_needs_a_category_and_entity_then_settles_and_routes(env):
    """A reviewer who takes responsibility must have chosen both; confirming records the
    correction (before/after) and routes a notice nobody owned."""
    ent, cat = env.entity_and_category()
    t = env.team([env.person()], default=True)
    n = env.notice(review_state="needs_review", failed_checks=["entity", "category"])
    with pytest.raises(HTTPException) as e:
        env.svc.review(env.admin, n.id, s.NoticeReviewSubmit(confirm=True))
    assert e.value.status_code == 422
    d = env.svc.review(env.admin, n.id, s.NoticeReviewSubmit(
        confirm=True, category_id=cat.id, legal_entity_id=ent.id, subject="Corrected subject"))
    assert d.review.state == "reviewed" and d.failed_checks == [] and d.subject == "Corrected subject"
    assert d.owner is not None and d.team.id == t.id
    ev = next(e for e in d.events if e.kind == "reviewed" and e.data is None)
    assert _audited(env, n, "notice.reviewed") >= 2 and ev


def test_review_is_refused_while_reading_and_for_an_unknown_category(env):
    n = env.notice(review_state="reading")
    with pytest.raises(HTTPException) as e:
        env.svc.review(env.admin, n.id, s.NoticeReviewSubmit(subject="x"))
    assert e.value.status_code == 409
    ready = env.notice(review_state="needs_review")
    with pytest.raises(HTTPException) as e:
        env.svc.review(env.admin, ready.id, s.NoticeReviewSubmit(category_id=new_uuid()))
    assert e.value.status_code == 404


def test_read_again_queues_a_fresh_reading_only_when_there_is_a_file_and_it_is_idle(env, monkeypatch):
    queued = []
    monkeypatch.setattr(reading, "queue_reading", lambda db, notice, actor_user_id: queued.append(notice.id))
    no_file = env.notice()
    with pytest.raises(HTTPException) as e:
        env.svc.read_again(env.admin, no_file.id)
    assert e.value.status_code == 409 and "no document" in e.value.detail
    n = env.with_file()
    d = env.svc.read_again(env.admin, n.id)
    assert queued == [n.id] and d.review.state == "reading" and "read_again" in _kinds(env, n)
    with pytest.raises(HTTPException) as e:  # already reading now
        env.svc.read_again(env.admin, n.id)
    assert e.value.status_code == 409


# --- deadlines through the service ---------------------------------------------------

def test_person_deadline_can_be_added_confirmed_replaced_and_cancelled_by_the_owner(env):
    n = env.notice(owner_user_id=env.admin.id)
    d = env.svc.add_deadline(env.admin, n.id, s.DeadlineCreate(due_date=date(2027, 1, 5), title="File reply"))
    dl = d.deadlines[0]
    assert dl.source_kind == "person" and dl.title == "File reply"
    d = env.svc.replace_deadline(env.admin, n.id, dl.id, s.DeadlineReplace(due_date=date(2027, 1, 9), note="extended"))
    assert [x.state for x in d.deadlines].count("superseded") == 1
    live = next(x for x in d.deadlines if x.state == "active")
    d = env.svc.cancel_deadline(env.admin, n.id, live.id, s.ReasonRequest(reason="no longer needed"))
    assert not any(x.state == "active" for x in d.deadlines)


def test_deadline_preview_counts_in_code(env):
    out = env.svc.deadline_preview(s.DeadlinePreviewRequest(
        deadline_facts=s.DeadlineFactsIn(stated=True, period_count=15, period_unit="days", runs_from="receipt",
                                         quote="within 15 days of receipt"),
        received_on=date(2026, 11, 28)))
    assert out.due == date(2026, 12, 13) and not out.needs_person


# --- list, summary, search -------------------------------------------------------------

def test_search_matches_reference_subject_case_number_and_document_text(env):
    """FR-044: ILIKE across the register's own fields, plus full text of the files.
    A wildcard typed by the user is a literal, not a pattern."""
    tag = new_uuid()[:8]
    by_subject = env.notice(subject=f"Zeta{tag} claim")
    by_case = env.notice(case_number=f"CS/{tag}/2026")
    by_text = env.with_file(content=f"The respondent shall deposit the Quibblesnort{tag}.".encode())
    doc = env.db.query(NoticeDocument).filter_by(notice_id=by_text.id).one()
    doc.extracted_text = f"The respondent shall deposit the Quibblesnort{tag} amount."
    env.db.flush()

    def ids(q):
        return {r.id for r in env.svc.list_notices(env.admin, s.NoticeListParams(q=q, tab="all")).items}

    assert ids(f"Zeta{tag}") == {by_subject.id}
    assert ids(f"CS/{tag}") == {by_case.id}
    assert by_text.id in ids(f"Quibblesnort{tag}")
    assert ids(by_subject.ref) >= {by_subject.id}
    assert ids("%") <= {n.id for n in env.db.query(Notice).filter(Notice.subject.ilike("%\\%%", escape="\\"))}


def test_queue_tabs_need_the_read_permission_and_summary_hides_their_counts(env):
    """FR-045: without notice:read the queue tabs are 403 and their counts are null."""
    env.perms["value"] = {"notice:assigned"}
    for tab in ("needs_review", "confirm_match"):
        with pytest.raises(HTTPException) as e:
            env.svc.list_notices(env.admin, s.NoticeListParams(tab=tab))
        assert e.value.status_code == 403
    out = env.svc.summary(env.admin)
    assert out.tabs.needs_review is None and out.tabs.possible_cases is None and not out.viewer.can_see_all
    env.perms["value"] = set(ALL)
    full = env.svc.summary(env.admin)
    assert full.tabs.needs_review is not None and full.viewer.is_admin


def test_summary_counts_overdue_unacknowledged_and_unconfirmed_and_rows_show_the_wait(env):
    base = env.svc.summary(env.admin)
    n = env.notice(owner_user_id=env.admin.id, routed_at=utcnow() - timedelta(minutes=90))
    env.db.add(NoticeDeadline(org_id=env.org, notice_id=n.id, kind="notice", due_date=utcnow().date() - timedelta(days=1),
                              source_kind="notice_wording", source_label="Counted", needs_confirmation=True))
    env.db.flush()
    now = env.svc.summary(env.admin)
    assert now.overdue == base.overdue + 1 and now.unacknowledged == base.unacknowledged + 1
    assert now.unconfirmed_deadlines == base.unconfirmed_deadlines + 1
    row = env.svc.serialize_row(n)
    assert row.waiting_minutes >= 90 and row.next_deadline.days_to_due == -1 and not row.acknowledged
    mine = env.svc.list_notices(env.admin, s.NoticeListParams(tab="all", unacknowledged=True, owner_user_id=env.admin.id))
    assert n.id in {r.id for r in mine.items} and mine.total >= 1


def test_the_detail_never_shows_a_notice_from_another_org(env):
    from app.auth.models import User

    n = env.notice()
    stranger = User(org_id=new_uuid(), email=f"{new_uuid()}@x.example", full_name="X", hashed_password="x",
                    status="active")
    with pytest.raises(HTTPException) as e:
        env.svc.get_detail(stranger, n.id)
    assert e.value.status_code == 404
