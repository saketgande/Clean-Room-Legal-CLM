"""Legal-notice mail must not become an intake request (spec 018 FR-002/003/007).

Failure modes guarded: a court notice filed as an intake request and auto-acknowledged; a
re-poll filing the same email twice; a bad attachment aborting or being stored; a failing
classifier losing the email instead of leaving it on the intake path.
"""

import base64
from datetime import UTC, datetime

import pytest
from sqlalchemy import select

import app.models  # noqa: F401
from app.auth.models import User
from app.core.database import SessionLocal
from app.intake import ingest
from app.intake.models import IntakeRequest
from app.notices import mail
from app.notices.models import Notice, NoticeDocument, NoticeEvent

PREFIX = "test-notice-mail-"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.rollback()
        for n in s.scalars(select(Notice).where(Notice.source_message_id.like(f"%{PREFIX}%"))).all():
            s.query(NoticeEvent).filter(NoticeEvent.notice_id == n.id).delete()
            s.query(NoticeDocument).filter(NoticeDocument.notice_id == n.id).delete()
            s.delete(n)
        for r in s.query(IntakeRequest).filter(IntakeRequest.external_message_id.like(f"%{PREFIX}%")):
            s.delete(r)
        s.commit()
        s.close()


@pytest.fixture
def org_id(db):
    return db.query(User).first().org_id


def _file(db, org_id, mid, attachments=()):
    return mail.file_email_as_notice(
        db, org_id=org_id, from_email="court@example.com", subject="Summons",
        body="You are summoned.", received_at=datetime(2026, 11, 2, tzinfo=UTC),
        external_message_id=PREFIX + mid, attachments=list(attachments),
    )


def test_files_body_and_good_attachment_and_lists_rejected(db, org_id):
    out = _file(db, org_id, "a", [("n.pdf", "application/pdf", PDF), ("empty.pdf", "application/pdf", b"")])
    n = db.get(Notice, out["id"])
    roles = {d.filename: d.role for d in db.query(NoticeDocument).filter_by(notice_id=n.id)}
    assert roles == {"email.txt": "email_body", "n.pdf": "attachment"}
    assert n.source == "email" and n.direction == "received" and n.received_on.isoformat() == "2026-11-02"
    ev = db.query(NoticeEvent).filter_by(notice_id=n.id, kind="registered").one()
    assert "empty.pdf" in ev.body


def test_same_message_is_idempotent(db, org_id):
    first = _file(db, org_id, "b")
    again = _file(db, org_id, "b")
    assert again["deduped"] and again["id"] == first["id"]


def test_classifier_failure_is_false(db, org_id, monkeypatch):
    import app.ai.gateway as gw

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(gw, "gateway_for", boom)
    assert mail.is_legal_notice(db, org_id, "s", "b", []) is False


def test_mock_verdict_is_not_a_notice(db, org_id):
    assert mail.is_legal_notice(db, org_id, "Summons", "court", []) is False


def test_m365_poll_files_notice_without_request_or_ack(db, monkeypatch):
    for k, v in [("intake_graph_tenant_id", "t"), ("intake_graph_client_id", "c"),
                 ("intake_graph_client_secret", "s"), ("intake_graph_mailbox", "l@example.com"),
                 ("intake_mailbox_auto_ack", True)]:
        monkeypatch.setattr(ingest.settings, k, v, raising=False)
    monkeypatch.setattr(ingest, "_graph_token", lambda: "t")
    msg = {"id": PREFIX + "m365", "subject": "Summons", "from": {"emailAddress": {"address": "c@x.com"}},
           "receivedDateTime": "2026-11-02T09:00:00Z", "hasAttachments": True,
           "body": {"contentType": "text", "content": "You are summoned."}}
    att = {"@odata.type": "#microsoft.graph.fileAttachment", "id": "1", "name": "n.pdf",
           "contentType": "application/pdf", "isInline": False,
           "contentBytes": base64.b64encode(PDF).decode()}

    class R:
        def __init__(self, p): self.p = p
        def raise_for_status(self): pass
        def json(self): return self.p

    posts = []
    monkeypatch.setattr(ingest.httpx, "get", lambda url, **k: R({"value": [att] if url.endswith("/attachments") else [msg]}))
    monkeypatch.setattr(ingest.httpx, "post", lambda *a, **k: posts.append(a) or R({}))
    monkeypatch.setattr(mail, "is_legal_notice", lambda *a, **k: True)
    out = ingest.IngestService(db).poll_mailbox()
    assert out["filed"][0]["notice"] is True and posts == []
    assert db.query(IntakeRequest).filter_by(external_message_id=PREFIX + "m365").count() == 0
    assert db.query(Notice).filter_by(source_message_id=PREFIX + "m365").count() == 1
    # a re-poll files nothing new
    ingest.IngestService(db).poll_mailbox()
    assert db.query(Notice).filter_by(source_message_id=PREFIX + "m365").count() == 1


def _fake_imap(monkeypatch, raw: bytes):
    from app.intake import gmail_sync

    class Imap:
        def login(self, *a): pass
        def select(self, *a, **k): return "OK", [b"1"]
        def logout(self): pass
        def uid(self, cmd, *a):
            if cmd == "search":
                return "OK", [b"1"]
            return "OK", [(b"1 (UID 1)", raw)]

    monkeypatch.setattr(gmail_sync.imaplib, "IMAP4_SSL", lambda *a, **k: Imap())
    monkeypatch.setattr(gmail_sync.settings, "intake_gmail_address", "l@example.com", raising=False)
    monkeypatch.setattr(gmail_sync.settings, "intake_gmail_app_password", "x", raising=False)


def _raw_email(mid: str) -> bytes:
    from email.message import EmailMessage

    m = EmailMessage()
    m["Message-ID"] = f"<{PREFIX}{mid}@x>"
    m["Subject"], m["From"], m["To"] = "Summons", "court@example.com", "l@example.com"
    m["Date"] = "Mon, 02 Nov 2026 09:00:00 +0000"
    m.set_content("You are summoned to appear.")
    m.add_attachment(PDF, maintype="application", subtype="pdf", filename="n.pdf")
    return m.as_bytes()


def test_gmail_sync_files_notice_not_request_and_is_idempotent(db, monkeypatch):
    from app.intake import gmail_sync

    _fake_imap(monkeypatch, _raw_email("gm"))
    monkeypatch.setattr(mail, "is_legal_notice", lambda *a, **k: True)
    monkeypatch.setattr(gmail_sync.email_triage_agent, "is_clm_related", lambda *a, **k: True)
    ext = f"gmail:<{PREFIX}gm@x>"
    out = gmail_sync.GmailSyncService(db).sync_gmail_inbox()
    assert out["filed"], out
    assert out["filed"][0]["notice"] is True
    n = db.query(Notice).filter_by(source_message_id=ext).one()
    assert {d.role for d in db.query(NoticeDocument).filter_by(notice_id=n.id)} == {"email_body", "attachment"}
    assert db.query(IntakeRequest).filter_by(external_message_id=ext).count() == 0
    gmail_sync.GmailSyncService(db).sync_gmail_inbox()
    assert db.query(Notice).filter_by(source_message_id=ext).count() == 1


def test_gmail_sync_non_notice_still_files_intake_request(db, monkeypatch):
    from app.intake import gmail_sync

    _fake_imap(monkeypatch, _raw_email("gi"))
    monkeypatch.setattr(mail, "is_legal_notice", lambda *a, **k: False)
    monkeypatch.setattr(gmail_sync.email_triage_agent, "is_clm_related", lambda *a, **k: True)
    ext = f"gmail:<{PREFIX}gi@x>"
    gmail_sync.GmailSyncService(db).sync_gmail_inbox()
    assert db.query(IntakeRequest).filter_by(external_message_id=ext).count() == 1
    assert db.query(Notice).filter_by(source_message_id=ext).count() == 0
