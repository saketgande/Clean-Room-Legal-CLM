"""Billed provider calls stay on the ledger when the caller rolls back, and the caps
count them. Guards FR-082 (spend undercounted) and rate-limit breaches after a rollback."""

import uuid

import pytest
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.integrations.ecourts import RateLimited
from app.notices.court.models import CourtProviderCall
from app.notices.court.provider_calls import CourtCalls


@pytest.fixture
def org_id(monkeypatch):
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    oid = str(uuid.uuid4())
    yield oid
    with SessionLocal() as s:
        s.execute(delete(CourtProviderCall).where(CourtProviderCall.org_id == oid))
        s.commit()


def test_ledger_row_survives_caller_rollback(db_session, org_id):
    CourtCalls(db_session, org_id, purpose="manual").refresh("DLCT010012342024")
    db_session.rollback()
    with SessionLocal() as s:
        rows = (
            s.execute(select(CourtProviderCall).where(CourtProviderCall.org_id == org_id))
            .scalars()
            .all()
        )
    assert len(rows) == 1 and rows[0].endpoint == "refresh" and rows[0].billed


def test_hour_cap_counts_committed_rows(db_session, org_id, monkeypatch):
    monkeypatch.setattr(settings, "ecourts_rate_per_hour", 1)
    calls = CourtCalls(db_session, org_id, purpose="manual")
    calls.refresh("DLCT010012342024")
    db_session.rollback()
    with pytest.raises(RateLimited):
        calls.refresh("DLCT010012342024")


def test_each_search_page_is_one_billed_row_with_purpose_and_entity(db_session, org_id):
    """Spend and caps count per page; a paged discovery must not be billed as one call."""
    from app.integrations.ecourts import SearchQuery

    calls = CourtCalls(db_session, org_id, purpose="discovery", legal_entity_id=None)
    q = SearchQuery(litigants=["Acme Traders"], page_size=2)
    assert calls.search_page(q, 1).has_next
    assert not calls.search_page(q, 2).has_next
    with SessionLocal() as s:
        rows = s.execute(
            select(CourtProviderCall).where(CourtProviderCall.org_id == org_id)
        ).scalars().all()
    assert len(rows) == 2 and all(r.endpoint == "search" and r.billed for r in rows)
    assert {r.purpose for r in rows} == {"discovery"}
