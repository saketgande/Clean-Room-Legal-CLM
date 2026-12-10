"""eCourtsIndia client: every documented error maps to a typed error, a changed body never
half-parses, the mock is deterministic, and nothing here ever touches the network."""

import json

import httpx
import pytest

from app.core.config import settings
from app.integrations import _ecourts_mock as m
from app.integrations import ecourts as ec

# Real field names from the live API (probed 2026-12-01), synthetic values.
BODY = {
    "cnr": "DLCT010012342024", "caseType": "CS", "caseStatus": "PENDING", "courtName": "District Court",
    "registrationNumber": "1/2024", "filingNumber": "9/2024", "filingYear": 2024,
    "filingDate": "2024-03-04", "nextHearingDate": "2026-12-15", "decisionDate": None,
    "lastHearingDate": "2026-10-01", "purpose": "EVIDENCE", "cnrCourtCode": "DLCT01", "courtNo": 7,
    "petitioners": ["A Ltd"], "respondents": ["B Ltd"], "petitionerAdvocates": ["Adv One"],
    "respondentAdvocates": [], "judges": ["J One"],
    "historyOfCaseHearings": [{"judge": "J One", "hearingDate": "2026-10-01", "purposeOfListing": "ARGUMENTS"}],
    "businessOnDateEntries": [{"date": "2026-10-01", "business": "Adjourned"}],
    "interimOrders": [{"orderDate": "2026-10-01", "description": "Interim Order", "orderUrl": "order-1.pdf"}],
    "judgmentOrders": [{"orderDate": "2026-11-01", "orderType": "Final Order", "orderUrl": "order-2.pdf"}],
    "linkCases": [{"filingNumber": "f", "caseNumber": "CSP/5/2020 ( main )"}],
}
CASE = {"courtCaseData": BODY, "entityInfo": {"dateModified": "2026-11-01T09:30:00.123456Z"}}


def case_with(**kw):
    return {**CASE, "courtCaseData": {**BODY, **kw}}


@pytest.fixture(autouse=True)
def _no_real_http(monkeypatch):
    """A real transport in this suite would spend credits; fail loudly instead."""

    def boom(*a, **k):
        raise AssertionError("real HTTP attempted")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", boom)


def live(handler):
    return ec.EcourtsIndiaProvider("test-key", "https://x.test/api/", 5, httpx.MockTransport(handler))


def ok(data):
    return httpx.Response(200, json={"data": data, "meta": {"request_id": "r"}})


def test_get_case_parses_and_sends_bearer():
    seen = {}

    def h(req):
        seen["auth"], seen["path"] = req.headers["authorization"], req.url.path
        return ok(CASE)

    case = live(h).get_case("DLCT010012342024")
    assert seen == {"auth": "Bearer test-key", "path": "/api/case/DLCT010012342024"}
    assert str(case.filing_date) == "2024-03-04" and case.case_number == "1/2024"
    assert [(o.ref, o.kind) for o in case.orders] == [("order-1.pdf", "interim"), ("order-2.pdf", "judgment")]
    assert case.status == "PENDING" and case.stage == "EVIDENCE" and case.court_number == "7"
    assert [(p.name, p.role) for p in case.parties] == [("A Ltd", "petitioner"), ("B Ltd", "respondent")]
    assert case.hearings[0].business == "Adjourned" and case.linked_cases == ["CSP/5/2020 ( main )"]
    assert case.provider_updated_at.year == 2026


@pytest.mark.parametrize(
    "status,exc",
    [(404, ec.CaseNotFound), (402, ec.OutOfCredits), (429, ec.RateLimited),
     (401, ec.AuthFailed), (403, ec.AuthFailed), (500, ec.ProviderDown), (503, ec.ProviderDown),
     (400, ec.FormatChanged)],
)
def test_error_mapping(status, exc):
    p = live(lambda r: httpx.Response(status, json={"error": {"code": "X", "message": "m"}}))
    with pytest.raises(exc) as e:
        p.get_case("DLCT010012342024")
    assert isinstance(e.value, ec.CourtProviderError)
    assert e.value.billed is False


def test_timeout_is_provider_down():
    def h(req):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ec.ProviderDown):
        live(h).refresh("DLCT010012342024")


@pytest.mark.parametrize(
    "resp",
    [
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[1]),
        httpx.Response(200, json={"nodata": 1}),
        httpx.Response(200, json={"data": {"nocase": 1}}),
        httpx.Response(200, json={"data": case_with(petitioners="oops")}),
        httpx.Response(200, json={"data": case_with(filingDate="not-a-date")}),
        httpx.Response(200, json={"data": case_with(cnr="OTHER")}),
    ],
)
def test_malformed_is_format_changed(resp):
    with pytest.raises(ec.FormatChanged):
        live(lambda r: resp).get_case("DLCT010012342024")


def test_bulk_refresh_bounds_and_status():
    p = live(lambda r: ok({"results": [{"cnr": "A", "status": "COMPLETED"},
                                       {"cnr": "B", "status": "FAILED"},
                                       {"cnr": "C", "status": "PROCESSING"},
                                       {"cnr": "D", "status": "NOT_REQUESTED"}]}))
    with pytest.raises(ValueError):
        p.bulk_refresh(["A"])
    assert p.bulk_refresh_status(["A", "B", "C", "D"]) == {
        "A": "done", "B": "failed", "C": "pending", "D": "failed"}
    bad = live(lambda r: ok({"results": [{"cnr": "A", "status": "???"}]}))
    with pytest.raises(ec.FormatChanged):
        bad.bulk_refresh_status(["A"])


def test_search_params_and_parse():
    seen = {}

    def h(req):
        seen["q"] = req.url.params.multi_items()
        return ok({"results": [{"cnr": "A", "petitioners": ["X"], "registrationNumber": "5/2020"}]})

    out = live(h).search(ec.SearchQuery(litigants=["Acme", "Beta"], court_levels=["HC"], page_size=10))
    assert ("litigants", "Acme") in seen["q"] and ("litigants", "Beta") in seen["q"]
    assert ("pageSize", "10") in seen["q"] and out[0].cnr == "A"
    assert out[0].case_number == "5/2020" and out[0].parties[0].name == "X"
    with pytest.raises(ec.FormatChanged):
        live(lambda r: ok({"nope": []})).search(ec.SearchQuery())
    with pytest.raises(ValueError):
        ec.SearchQuery(page_size=500)


def test_order_document_decodes_pdf_and_text_and_uses_the_long_timeout():
    """order-md is the only call that returns the PDF; a wrong path gave metadata only."""
    import base64

    seen = {}

    def h(req):
        seen["path"], seen["timeout"] = req.url.path, req.extensions["timeout"]["read"]
        return ok({"cnr": "C", "filename": "order-1.pdf", "markdownContent": "ORDER text",
                   "pdfBase64": base64.b64encode(b"%PDF-1.4 x").decode()})

    pdf, text = live(h).order_document("C", "order-1.pdf")
    assert (pdf, text) == (b"%PDF-1.4 x", "ORDER text")
    assert seen == {"path": "/api/case/C/order-md/order-1.pdf", "timeout": ec.ORDER_TIMEOUT_SECONDS}
    assert live(lambda r: httpx.Response(404)).order_document("C", "o") == (None, None)


def test_order_document_refuses_a_file_that_is_not_a_pdf_and_maps_429():
    """A stored non-PDF would be served to a person as a court order."""
    import base64

    bad = ok({"pdfBase64": base64.b64encode(b"<html>").decode(), "markdownContent": "t"})
    with pytest.raises(ec.FormatChanged):
        live(lambda r: bad).order_document("C", "o")
    with pytest.raises(ec.RateLimited) as e:
        live(lambda r: httpx.Response(429, headers={"Retry-After": "12"})).order_document("C", "o")
    assert e.value.retry_after == 12


def test_gate_selects_provider(monkeypatch):
    monkeypatch.setattr(settings, "court_sync_enabled", False)
    monkeypatch.setattr(settings, "mock_ecourts", True)
    assert ec.get_court_provider() is None
    monkeypatch.setattr(settings, "court_sync_enabled", True)
    assert isinstance(ec.get_court_provider(), m.MockCourtProvider)
    monkeypatch.setattr(settings, "mock_ecourts", False)
    monkeypatch.setattr(settings, "ecourts_api_key", None)
    assert ec.get_court_provider() is None
    monkeypatch.setattr(settings, "ecourts_api_key", "k")
    assert isinstance(ec.get_court_provider(), ec.EcourtsIndiaProvider)


def test_mock_fixtures_deterministic_and_complete():
    a, b = m.MockCourtProvider(), m.MockCourtProvider()
    for cnr in (m.DISTRICT_CNR, m.HIGH_COURT_CNR, m.TRIBUNAL_CNR):
        assert json.dumps(a.get_case(cnr).model_dump(mode="json")) == json.dumps(
            b.get_case(cnr).model_dump(mode="json"))
    assert a.get_case(m.HIGH_COURT_CNR).court_level == "HC"
    assert a.get_case(m.TRIBUNAL_CNR).is_official_cnr is False
    with pytest.raises(ec.CaseNotFound):
        a.get_case(m.UNKNOWN_CNR)
    assert len(a.search(ec.SearchQuery(litigants=[m.MULTI_NAME]))) >= 3
    sim = a.search(ec.SearchQuery(litigants=[m.SIMILAR_NAME]))
    assert [c.cnr for c in sim] == ["KACT010033342024"]


def test_mock_new_order_after_refresh():
    p = m.MockCourtProvider()
    assert len(p.get_case(m.NEW_ORDER_CNR).orders) == 1
    p.refresh(m.NEW_ORDER_CNR)
    assert [o.ref for o in p.get_case(m.NEW_ORDER_CNR).orders] == ["ord-1", "ord-2"]
    pdf, text = p.order_document(m.NEW_ORDER_CNR, "ord-2")
    assert pdf.startswith(b"%PDF") and "15 days" in text
    assert p.order_document(m.NEW_ORDER_CNR, "zzz") == (None, None)
    assert p.bulk_refresh_status([m.NEW_ORDER_CNR, m.UNKNOWN_CNR]) == {
        m.NEW_ORDER_CNR: "done", m.UNKNOWN_CNR: "failed"}


@pytest.mark.parametrize(
    "code,name,level",
    [("SCIN01", None, "SC"), (None, "Supreme Court of India", "SC"), ("DLHC01", None, "HC"),
     ("HCBM02", "Bombay High Court", "HC"), ("WBCHCO", None, "HC"), ("NCLTMB0", None, "TRIBUNAL"),
     ("ITAMBIT", None, "TRIBUNAL"), ("CESMUSV", None, "TRIBUNAL"), ("JAG123", None, "TRIBUNAL"),
     (None, "District Consumer Commission (e-Jagriti)", "TRIBUNAL"), ("DLND02", "Delhi District Court", "DC"),
     ("KABC01", None, "DC"), (None, None, None)],
)
def test_court_level_is_derived_from_code_and_name(code, name, level):
    """The vendor sends no level; matching's SC gate and the tribunal-CNR rule depend on it."""
    assert ec.derive_court_level(code, name) == level


def test_parsed_rows_carry_a_court_level():
    assert ec._parse_summary({"cnr": "A", "courtCode": "DLHC01"}).court_level == "HC"
    assert ec._parse_case(case_with(cnrCourtCode="NCLTMB0")).court_level == "TRIBUNAL"


def test_search_page_sends_paging_and_sort_and_no_date_floor_and_parses_totals():
    """Discovery pages every result: page/pageSize/sortBy go out, no filingDateFrom unless asked."""
    seen = []

    def h(req):
        seen.append(dict(req.url.params.multi_items()))
        return ok({"results": [{"cnr": "A", "caseStatus": "DISPOSED", "registrationDate": "2020-01-02T00:00:00",
                                "nextHearingDate": None, "decisionDate": "2021-08-12"}],
                   "totalHits": 450, "page": 2, "totalPages": 3, "hasNextPage": True})

    p = live(h)
    pg = p.search_page(ec.SearchQuery(litigants=["Acme"], page_size=200), 2)
    q = seen[0]
    assert q["page"] == "2" and q["pageSize"] == "200" and q["sortBy"] == "filingDate desc"
    assert "filingDateFrom" not in q and "sortOrder" not in q
    assert (pg.total_hits, pg.page, pg.total_pages, pg.has_next) == (450, 2, 3, True)
    r = pg.hits[0]
    assert r.case_status == "DISPOSED" and str(r.registration_date) == "2020-01-02"
    assert r.next_hearing_date is None and str(r.decision_date) == "2021-08-12"
    p.search_page(ec.SearchQuery(filed_from=m.date(2026, 11, 1)), 1)
    assert seen[1]["filingDateFrom"] == "2026-11-01"
    assert [x.cnr for x in p.search(ec.SearchQuery())] == ["A"] and seen[2]["page"] == "1"


def test_search_page_has_next_falls_back_to_total_pages_then_page_fullness():
    def run(body, size):
        return live(lambda r: ok(body)).search_page(ec.SearchQuery(page_size=size), 1).has_next

    row = {"cnr": "A"}
    assert run({"results": [row], "totalPages": 2}, 5) is True
    assert run({"results": [row], "totalPages": 1}, 5) is False
    assert run({"results": [row] * 5}, 5) is True
    assert run({"results": [row] * 2}, 5) is False


def test_parse_case_still_parses_with_search_fields_in_the_summary():
    c = ec._parse_case(CASE)
    assert c.next_hearing_date.isoformat() == "2026-12-15" and c.decision_date is None
    assert c.case_status == "PENDING" and c.status == "PENDING"


def test_mock_pages_deterministically():
    mock = m.MockCourtProvider()
    q = ec.SearchQuery(litigants=[m.MULTI_NAME], page_size=2)
    p1, p2 = mock.search_page(q, 1), mock.search_page(q, 2)
    assert p1.total_hits == 3 and p1.has_next and not p2.has_next and len(p2.hits) == 1
    assert {h.cnr for h in p1.hits}.isdisjoint(h.cnr for h in p2.hits)
    z = mock.search_page(ec.SearchQuery(litigants=[m.SIMILAR_NAME]), 1).hits[0]
    assert z.case_status == "DISPOSED" and str(z.decision_date) == "2021-08-12"


@pytest.mark.parametrize("raw,want", [
    (["Consumer Protection Act, 2019", " ", 5], ["Consumer Protection Act, 2019"]),
    ([{"act": "Negotiable Instruments Act, 1881", "section": "138"}, {"actAndSection": "IPC 420"}, {}],
     ["Negotiable Instruments Act, 1881, 138", "IPC 420"]),
    (None, []), ("not a list", []), ({"act": "x"}, []),
])
def test_acts_parse_defensively(raw, want):
    """A vendor shape change in actsAndSections must give [] / fewer acts, never an error on a case fetch."""
    assert ec._acts(raw) == want
    row = {"cnr": "DLCT010012342024", "courtName": "x"}
    if raw is not None:
        row["actsAndSections"] = raw
    assert ec._parse_summary(row).acts == want
    assert ec._parse_case({"courtCaseData": row}).acts == want


def test_mock_fixtures_carry_acts():
    """The category agent's acts input needs realistic acts on two fixtures."""
    cases = m._fixtures()
    assert cases[m.DISTRICT_CNR].acts == ["Consumer Protection Act, 2019"]
    assert "Negotiable Instruments Act, 1881, s.138" in cases[m.NEW_ORDER_CNR].acts
