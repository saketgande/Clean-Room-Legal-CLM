"""Deterministic stand-in for eCourtsIndia. No network, no randomness, no clock."""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.integrations.ecourts import (
    CaseNotFound,
    ProviderCase,
    ProviderCaseSummary,
    ProviderHearing,
    ProviderOrder,
    ProviderParty,
    RefreshStatus,
    SearchPage,
    SearchQuery,
)

DISTRICT_CNR = "DLCT010012342024"
HIGH_COURT_CNR = "DLHC010055672023"
TRIBUNAL_CNR = "NCLT-MUM-2024-000123"  # vendor-generated, not a 16-char CNR
NEW_ORDER_CNR = "MHPU010098762024"  # gains an order once refreshed
UNKNOWN_CNR = "XXXX000000002024"
MULTI_NAME = "Acme Traders"  # search hits three candidates
SIMILAR_NAME = "Zenith Corp"  # search hits one near-miss ("Zenith Corporation Pvt Ltd")

_UPDATED = datetime(2026, 11, 1, 9, 30, tzinfo=UTC)


def _parties(a: str, b: str) -> list[ProviderParty]:
    return [ProviderParty(name=a, role="petitioner"), ProviderParty(name=b, role="respondent")]


def _case(cnr: str, level: str, court: str, number: str, a: str, b: str, **kw) -> ProviderCase:
    return ProviderCase(
        cnr=cnr,
        court_level=level,
        court_name=court,
        case_number=number,
        case_type=number.split("/")[0],
        filing_year=2024,
        filing_date=date(2024, 3, 4),
        parties=_parties(a, b),
        title=f"{a} v. {b}",
        status="pending",
        case_status=kw.pop("case_status", "Pending"),
        registration_date=date(2024, 3, 5),
        provider_updated_at=_UPDATED,
        **kw,
    )


def _fixtures() -> dict[str, ProviderCase]:
    return {
        DISTRICT_CNR: _case(
            DISTRICT_CNR, "DC", "District Court, Delhi", "CS/1234/2024",
            "Sample Industries Limited", "Acme Traders Pvt Ltd",
            court_code="DLCT01", stage="Evidence",
            acts=["Consumer Protection Act, 2019"], next_hearing_date=date(2026, 12, 15),
            last_hearing_date=date(2026, 10, 20),
            hearings=[ProviderHearing(hearing_date=date(2026, 10, 20), purpose="Arguments")],
        ),
        HIGH_COURT_CNR: _case(
            HIGH_COURT_CNR, "HC", "High Court of Delhi", "WP(C)/5567/2023",
            "Sample Industries Limited", "Union of India",
            court_code="DLHC01", stage="Admission", next_hearing_date=date(2027, 1, 20),
            orders=[ProviderOrder(ref="ord-1", kind="order", order_date=date(2026, 9, 1),
                                  description="Notice issued")],
        ),
        TRIBUNAL_CNR: _case(
            TRIBUNAL_CNR, "TRIBUNAL", "NCLT Mumbai", "CP/123/2024",
            "Sample Industries Limited", "Orion Finance Ltd",
            is_official_cnr=False, stage="Hearing", next_hearing_date=date(2026, 12, 3),
        ),
        NEW_ORDER_CNR: _case(
            NEW_ORDER_CNR, "DC", "District Court, Pune", "CS/987/2024",
            "Sample Industries Limited", "Bolt Logistics",
            court_code="MHPU01", stage="Orders",
            acts=["Negotiable Instruments Act, 1881, s.138"], next_hearing_date=date(2026, 12, 9),
            orders=[ProviderOrder(ref="ord-1", kind="order", order_date=date(2026, 10, 1))],
        ),
        # Search-only fixtures: more candidates for the same name, and a near-miss name.
        "DLCT010099012024": _case(
            "DLCT010099012024", "DC", "District Court, Delhi", "CS/77/2024",
            "Acme Traders Pvt Ltd", "Other Co",
        ),
        "MHPU010011122024": _case(
            "MHPU010011122024", "DC", "District Court, Pune", "CS/88/2024",
            "Acme Traders", "Third Co",
        ),
        "KACT010033342024": _case(
            "KACT010033342024", "DC", "District Court, Bengaluru", "CS/55/2024",
            "Zenith Corporation Pvt Ltd", "Fourth Co",
            case_status="DISPOSED", decision_date=date(2021, 8, 12),
        ),
    }


# Smallest PDF a reader opens: one empty page.
TINY_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")

_ORDER_TEXTS = {
    (DISTRICT_CNR, "ord-1"): "ORDER. Evidence to be led on the next date.",
    (NEW_ORDER_CNR, "ord-1"): "ORDER. The respondent shall file a written statement within 30 days.",
    (NEW_ORDER_CNR, "ord-2"): "ORDER. Matter adjourned. Reply to be filed within 15 days of this order.",
    (HIGH_COURT_CNR, "ord-1"): "ORDER. Issue notice. Counter affidavit within four weeks.",
}


class MockCourtProvider:
    name = "mock"

    def __init__(self) -> None:
        self._cases = _fixtures()
        self._refreshed: set[str] = set()

    def _known(self, cnr: str) -> ProviderCase:
        case = self._cases.get(cnr)
        if case is None:
            raise CaseNotFound("case not found")
        if cnr == NEW_ORDER_CNR and cnr in self._refreshed and len(case.orders) == 1:
            case = case.model_copy(
                update={
                    "orders": [
                        *case.orders,
                        ProviderOrder(ref="ord-2", kind="order", order_date=date(2026, 11, 20),
                                      description="Adjourned; reply due"),
                    ],
                    "provider_updated_at": datetime(2026, 11, 21, 9, 0, tzinfo=UTC),
                }
            )
            self._cases[cnr] = case
        return case

    def get_case(self, cnr: str) -> ProviderCase:
        return self._known(cnr)

    def refresh(self, cnr: str) -> None:
        self._known(cnr)
        self._refreshed.add(cnr)

    def bulk_refresh(self, cnrs: list[str]) -> None:
        if not 2 <= len(cnrs) <= 50:
            raise ValueError("bulk refresh takes 2 to 50 CNRs")
        self._refreshed.update(c for c in cnrs if c in self._cases)

    def bulk_refresh_status(self, cnrs: list[str]) -> dict[str, RefreshStatus]:
        return {c: ("done" if c in self._cases else "failed") for c in cnrs}

    def search(self, query: SearchQuery) -> list[ProviderCaseSummary]:
        return self.search_page(query, 1).hits

    def search_page(self, query: SearchQuery, page: int = 1) -> SearchPage:
        hits = []
        for c in self._cases.values():
            if query.cnrs and c.cnr not in query.cnrs:
                continue
            if query.court_levels and c.court_level not in query.court_levels:
                continue
            if query.case_numbers and c.case_number not in query.case_numbers:
                continue
            if query.litigants and not any(
                _same_first_word(q, p.name) for q in query.litigants for p in c.parties
            ):
                continue
            hits.append(ProviderCaseSummary(**c.model_dump(include=set(ProviderCaseSummary.model_fields))))
        size, start = query.page_size, (page - 1) * query.page_size
        pages = max(1, -(-len(hits) // size))
        return SearchPage(hits=hits[start : start + size], total_hits=len(hits), page=page,
                          total_pages=pages, has_next=page < pages)

    def order_document(self, cnr: str, order_ref: str) -> tuple[bytes | None, str | None]:
        text = _ORDER_TEXTS.get((cnr, order_ref))
        return (TINY_PDF, text) if text else (None, None)


def _same_first_word(a: str, b: str) -> bool:
    # Deliberately loose, like a vendor name search: "Acme Traders" also finds "Acme Traders Pvt Ltd".
    return a.casefold().split()[:1] == b.casefold().split()[:1]
