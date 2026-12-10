"""Registering a notice: validate the bytes, store them, write the rows (spec 018).

Mirrors `create_contract_from_upload`'s invariants: validate before persisting, and once
bytes are stored any failure deletes them. Reading happens afterwards, in a job.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy import select

from app.contract_files.models import StorageObject
from app.contract_files.service import _scan_for_malware, ingest_upload, validate_upload_mime
from app.core.config import settings
from app.integrations.storage import StorageBackend, storage_service
from app.notices import history, raised_by
from app.notices.models import Notice, NoticeDocument

logger = logging.getLogger(__name__)

# ingest_upload is the web route's hardened read (size cap, empty, MIME + magic sniff, ClamAV).
__all__ = ["IncomingFile", "check_incoming_file", "ingest_upload", "register_notice"]

# Columns a caller may not preset through `fields`: identity, ownership, and states that
# only the pipeline moves.
_PROTECTED = {"id", "org_id", "ref", "direction", "source", "source_message_id", "review_state",
              "possible_duplicate_of_id", "raised_by", "raised_by_source", "raised_by_reason",
              "created_at", "updated_at", "deleted_at"}


@dataclass(frozen=True)
class IncomingFile:
    filename: str
    mime_type: str
    content: bytes
    role: Literal["original", "email_body", "attachment"]


def check_incoming_file(filename: str, mime_type: str | None, content: bytes) -> str:
    """Sync gate for mail attachments (the web route uses `ingest_upload`): empty -> 422,
    over the cap -> 413, type/bytes mismatch -> 415, infected -> 422/503.
    Returns the canonical mime type."""
    if not content:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{filename} is empty")
    if len(content) > settings.max_upload_size_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"{filename} is larger than the upload limit")
    canonical = validate_upload_mime(content, mime_type)
    _scan_for_malware(content)
    return canonical


def _flag_duplicate(db, notice: Notice, hashes: list[str]) -> Notice | None:
    """An earlier, not-closed notice holding a file with the same hash. Both are kept."""
    return db.scalars(
        select(Notice).join(NoticeDocument, NoticeDocument.notice_id == Notice.id).where(
            Notice.org_id == notice.org_id, Notice.id != notice.id, Notice.deleted_at.is_(None),
            Notice.status != "closed", NoticeDocument.sha256.in_(hashes),
        ).order_by(Notice.created_at).limit(1)
    ).first()


def register_notice(
    db, *, org_id: str, actor_user_id: str | None, direction: str, source: str,
    files: list[IncomingFile], received_via: str | None = None, received_on: date | None = None,
    served_on: date | None = None, source_message_id: str | None = None, fields: dict | None = None,
    review_state: str = "reading", storage: StorageBackend | None = None,
) -> Notice:
    """Store every file, write notice + document rows, flag a possible duplicate, record
    `notice.registered`, commit, then queue reading. On ANY failure before the commit
    completes every stored key is deleted, the transaction rolled back, and the error re-raised."""
    storage = storage or storage_service
    stored_keys: list[str] = []
    try:
        notice = Notice(
            org_id=org_id, direction=direction, source=source, source_message_id=source_message_id,
            received_via=received_via, received_on=received_on, served_on=served_on,
            review_state=review_state, created_by_user_id=actor_user_id, updated_by_user_id=actor_user_id,
        )
        for key, value in (fields or {}).items():
            if key in Notice.__table__.columns and key not in _PROTECTED:
                setattr(notice, key, value)
        db.add(notice)
        db.flush()  # the ref comes from a sequence default
        db.refresh(notice)
        for f in files:
            stored = storage.save_bytes(
                org_id=org_id, filename=f.filename, mime_type=f.mime_type, content=f.content
            )
            stored_keys.append(stored.storage_key)
            obj = StorageObject(
                org_id=org_id, storage_key=stored.storage_key, filename=stored.filename,
                mime_type=stored.mime_type, size_bytes=stored.size_bytes, sha256_hash=stored.sha256_hash,
                created_by_user_id=actor_user_id, updated_by_user_id=actor_user_id,
            )
            db.add(obj)
            db.flush()
            db.add(NoticeDocument(
                org_id=org_id, notice_id=notice.id, storage_object_id=obj.id, filename=stored.filename,
                mime_type=stored.mime_type, size_bytes=stored.size_bytes, sha256=stored.sha256_hash,
                role=f.role, created_by_user_id=actor_user_id, updated_by_user_id=actor_user_id,
            ))
        db.flush()
        history.record(
            db, notice, action="notice.registered", kind="registered", actor_user_id=actor_user_id,
            body=f"Notice {notice.ref} registered ({source}, {len(files)} file(s))",
            data={"source": source, "direction": direction, "files": [f.filename for f in files]},
        )
        if files:
            dup = _flag_duplicate(db, notice, _hashes(db, notice))
            if dup is not None:
                notice.possible_duplicate_of_id = dup.id
                history.record(
                    db, notice, action="notice.duplicate_flagged", kind="duplicate_flagged",
                    actor_user_id=actor_user_id,
                    body=f"A file matches one already on {dup.ref}; both are kept",
                    data={"duplicate_of": dup.id, "duplicate_ref": dup.ref},
                )
        raised_by.refresh(db, notice, actor_user_id=actor_user_id)
        db.commit()
    except Exception:
        db.rollback()
        for key in stored_keys:
            try:
                storage.delete_bytes_permanently(key)
            except Exception:  # never mask the original failure
                logger.exception("Could not delete stored bytes %s after a failed registration", key)
        raise
    if review_state == "reading" and files:
        from app.notices.reading import queue_reading

        queue_reading(db, notice, actor_user_id=actor_user_id)
    return notice


def _hashes(db, notice: Notice) -> list[str]:
    return list(db.scalars(select(NoticeDocument.sha256).where(NoticeDocument.notice_id == notice.id)))
