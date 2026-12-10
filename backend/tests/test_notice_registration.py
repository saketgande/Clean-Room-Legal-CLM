"""Registering a notice (spec 018, AC-001/003/004/005/006/007/008).

Runs on the test database inside one transaction that is rolled back (commit is swapped
for flush); storage is an in-memory fake so nothing touches disk. The failure modes
guarded: a rejected file leaving bytes behind, a failure after save_bytes orphaning the
stored object, and a duplicate being silently dropped instead of flagged.
"""

import hashlib
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.integrations.storage import StoredBytes
from app.notices import registration as reg
from app.notices.models import Notice, NoticeDocument, NoticeEvent
from app.notices.registration import IncomingFile, check_incoming_file, register_notice


class FakeStorage:
    def __init__(self, fail_on_save: int | None = None):
        self.objects: dict[str, bytes] = {}
        self.deleted: list[str] = []
        self.fail_on_save, self.saves = fail_on_save, 0

    def save_bytes(self, *, org_id, filename, mime_type, content):
        self.saves += 1
        if self.fail_on_save == self.saves:
            raise OSError("disk full")
        key = f"{org_id}/{uuid.uuid4()}_{filename}"
        self.objects[key] = content
        return StoredBytes(key, filename, mime_type, len(content), hashlib.sha256(content).hexdigest())

    def delete_bytes_permanently(self, key):
        self.deleted.append(key)
        self.objects.pop(key, None)


def _pdf(tag: str | None = None) -> bytes:
    return b"%PDF-1.4\n" + (tag or str(uuid.uuid4())).encode()


def _file(content: bytes | None = None, name="notice.pdf", role="original") -> IncomingFile:
    return IncomingFile(name, "application/pdf", content or _pdf(), role)


@pytest.fixture
def env(db_session, monkeypatch):
    import app.models  # noqa: F401  (every table, so FKs resolve on flush)
    from app.auth.models import User

    user = db_session.query(User).filter(User.org_id.is_not(None)).first()
    if user is None:
        pytest.skip("no user in the test database")
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    from app.notices import reading

    queued = []
    monkeypatch.setattr(reading, "dispatch_job", lambda db, *, job: queued.append(job.id) or job)
    return db_session, user, FakeStorage(), queued


def _register(env, files, **kw) -> Notice:
    db, user, storage, _ = env
    return register_notice(db, org_id=user.org_id, actor_user_id=user.id, direction="received",
                           source="upload", files=files, storage=storage, **kw)


def test_register_stores_bytes_rows_ref_and_queues_reading(env):
    """AC-001/008: the stored bytes hash to what was uploaded, the notice gets a ref, an
    audit-backed `registered` event, and a reading job is queued after the commit."""
    db, _, storage, queued = env
    content = _pdf()
    notice = _register(env, [_file(content)], received_via="courier")
    (doc,) = db.scalars(select(NoticeDocument).where(NoticeDocument.notice_id == notice.id)).all()
    assert notice.ref.startswith("NOT-") and notice.review_state == "reading"
    assert notice.received_via == "courier"
    assert doc.sha256 == hashlib.sha256(content).hexdigest() and doc.role == "original"
    from app.contract_files.models import StorageObject

    assert storage.objects[db.get(StorageObject, doc.storage_object_id).storage_key] == content
    kinds = db.scalars(select(NoticeEvent.kind).where(NoticeEvent.notice_id == notice.id)).all()
    assert "registered" in kinds
    assert len(queued) == 1


def test_register_without_reading_queues_nothing(env):
    """A notice registered already reviewed (e.g. a sent notice) is not read."""
    _, _, _, queued = env
    notice = _register(env, [_file()], review_state="not_applicable")
    assert notice.review_state == "not_applicable" and queued == []


def test_fields_preset_but_protected_columns_are_ignored(env):
    notice = _register(env, [_file()], fields={"subject": "Demand", "org_id": "x", "review_state": "passed"})
    assert notice.subject == "Demand" and notice.org_id != "x" and notice.review_state == "reading"


def test_type_mismatch_is_415(env):
    """AC-003: the declared PDF type must match the file's own bytes."""
    with pytest.raises(HTTPException) as err:
        check_incoming_file("a.pdf", "application/pdf", b"not a pdf at all")
    assert err.value.status_code == 415


def test_unlisted_type_is_415():
    with pytest.raises(HTTPException) as err:
        check_incoming_file("a.exe", "application/x-msdownload", b"MZ\x00")
    assert err.value.status_code == 415


def test_oversize_is_413(monkeypatch):
    monkeypatch.setattr(reg.settings, "max_upload_size_bytes", 10)
    with pytest.raises(HTTPException) as err:
        check_incoming_file("a.pdf", "application/pdf", _pdf("x" * 50))
    assert err.value.status_code == 413


def test_empty_is_422():
    with pytest.raises(HTTPException) as err:
        check_incoming_file("a.pdf", "application/pdf", b"")
    assert err.value.status_code == 422


def test_infected_file_is_refused_before_anything_is_stored(env, monkeypatch):
    """AC-004: the scan runs in the gate, so an infected file never reaches storage or the rows."""
    db, _, storage, _ = env

    def infected(content):
        raise HTTPException(422, "Malware detected")

    monkeypatch.setattr(reg, "_scan_for_malware", infected)
    content = _pdf()
    with pytest.raises(HTTPException) as err:
        check_incoming_file("a.pdf", "application/pdf", content)
    assert err.value.status_code == 422
    assert storage.objects == {}
    assert db.scalar(select(func.count()).select_from(NoticeDocument).where(
        NoticeDocument.sha256 == hashlib.sha256(content).hexdigest())) == 0


def test_failure_after_save_bytes_deletes_every_stored_key(env):
    """AC-005: the second file fails to save; the first file's bytes must not be orphaned
    and no notice or document row may remain."""
    db, user, _, _ = env
    storage = FakeStorage(fail_on_save=2)
    first = _pdf()
    with pytest.raises(OSError):
        register_notice(db, org_id=user.org_id, actor_user_id=user.id, direction="received", source="upload",
                        files=[_file(first), _file(name="b.pdf")], storage=storage)
    assert storage.saves == 2 and storage.objects == {} and len(storage.deleted) == 1
    assert db.scalar(select(func.count()).select_from(NoticeDocument).where(
        NoticeDocument.sha256 == hashlib.sha256(first).hexdigest())) == 0


def test_failure_in_the_event_write_also_deletes_the_bytes(env, monkeypatch):
    """AC-005: any exception after the first save, not only a storage error."""
    db, user, _, _ = env
    storage = FakeStorage()
    monkeypatch.setattr(reg.history, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("audit down")))
    with pytest.raises(RuntimeError):
        register_notice(db, org_id=user.org_id, actor_user_id=user.id, direction="received", source="upload",
                        files=[_file()], storage=storage)
    assert storage.objects == {} and len(storage.deleted) == 1


def test_same_file_twice_is_flagged_and_both_kept(env):
    """AC-006: a duplicate is a warning with a link, never a refusal."""
    db, *_ = env
    content = _pdf()
    first = _register(env, [_file(content)])
    second = _register(env, [_file(content)])
    assert second.possible_duplicate_of_id == first.id and first.possible_duplicate_of_id is None
    assert db.get(Notice, first.id) and db.get(Notice, second.id)
    kinds = db.scalars(select(NoticeEvent.kind).where(NoticeEvent.notice_id == second.id)).all()
    assert "duplicate_flagged" in kinds


def test_a_closed_notice_is_not_a_duplicate_target(env):
    content = _pdf()
    first = _register(env, [_file(content)])
    first.status, first.closure_reason = "closed", "closed"
    second = _register(env, [_file(content)])
    assert second.possible_duplicate_of_id is None


def test_email_notice_keeps_body_and_attachments_with_roles(env):
    db, *_ = env
    body = IncomingFile("body.txt", "text/plain", b"Please see attached demand", "email_body")
    notice = _register(env, [body, _file(role="attachment")], source_message_id=f"<{uuid.uuid4()}@x>",
                       received_via="email")
    roles = sorted(db.scalars(select(NoticeDocument.role).where(NoticeDocument.notice_id == notice.id)))
    assert roles == ["attachment", "email_body"]
