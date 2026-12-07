"""Page references in the reading panel (spec 018, A2.7, T054).

Failure modes guarded: a page number invented for a value the document does not contain,
a page given from a document with no page_map (old rows), and reading not keeping the
page_map the reader returned.
"""

import asyncio
import uuid
from types import SimpleNamespace

from app.contract_files.models import StorageObject
from app.notices import reading, service
from app.notices.models import Notice, NoticeDocument

TEXT = "Page one header.\nGeneral words.\nPage two says Beta Traders must pay.\nclosing words"
MAP = {"1": {"start": 0, "end": 31}, "2": {"start": 32, "end": len(TEXT)}}


def _doc(text=TEXT, page_map=MAP):
    return SimpleNamespace(extracted_text=text, page_map=page_map)


def _notice(**reading_fields):
    blank = {"value": None, "confidence": "low"}
    r = {"status": "done", "parties": {"value": ["Beta Traders"], "confidence": "high"},
         "deadline": {"facts": {"quote": "Beta   Traders must\npay"}, "confidence": "high"}, **reading_fields}
    return SimpleNamespace(reading={**{k: blank for k in (
        "category_key", "addressed_to", "counterparty_name", "court_name", "court_level", "case_number",
        "case_type", "case_year", "printed_cnr", "notice_date", "received_or_served_date", "summary",
        "urgency")}, **r})


def test_page_found_across_whitespace_and_case():
    view = service._reading_view(_notice(counterparty_name={"value": "beta traders", "confidence": "high"}),
                                 [_doc()])
    assert view["counterparty_name"]["page"] == 2
    assert view["parties"]["page"] == 2
    assert view["deadline"]["page"] == 2  # the quote spans a line break


def test_page_none_when_not_found_or_no_page_map_or_no_value():
    n = _notice(counterparty_name={"value": "Gamma Ltd", "confidence": "high"})
    assert service._reading_view(n, [_doc()])["counterparty_name"]["page"] is None
    n = _notice(counterparty_name={"value": "Beta Traders", "confidence": "high"})
    assert service._reading_view(n, [_doc(page_map=None)])["counterparty_name"]["page"] is None
    assert service._reading_view(n, [])["counterparty_name"]["page"] is None
    assert service._reading_view(n, [_doc()])["summary"]["page"] is None


def test_reading_stores_the_page_map(db_session, monkeypatch):
    from app.auth.models import User

    user = db_session.query(User).filter(User.org_id.is_not(None)).first()
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    notice = Notice(org_id=user.org_id, direction="received", source="upload", review_state="reading")
    db_session.add(notice)
    db_session.flush()
    obj = StorageObject(org_id=user.org_id, storage_key=f"t/{uuid.uuid4()}", filename="a.pdf",
                        mime_type="application/pdf", size_bytes=1, sha256_hash="0" * 64)
    db_session.add(obj)
    db_session.flush()
    doc = NoticeDocument(org_id=user.org_id, notice_id=notice.id, storage_object_id=obj.id, filename="a.pdf",
                         mime_type="application/pdf", size_bytes=1, sha256="0" * 64, role="original")
    db_session.add(doc)
    db_session.flush()

    async def fake_resolve(**kw):
        return SimpleNamespace(text=TEXT, method="pdf_text", quality_score=1.0, page_map=MAP)

    monkeypatch.setattr(reading, "_resolve_extracted_text", fake_resolve)
    monkeypatch.setattr(reading.storage_service, "read_bytes", lambda key: b"x")
    asyncio.run(reading._read_documents(db_session, notice))
    assert doc.page_map == MAP and doc.text_status == "done"
