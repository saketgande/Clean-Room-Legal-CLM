"""eCourtsIndia client — the ONLY module that makes HTTP calls to the court-data vendor.

Strict by design: a body that is not what we expect raises FormatChanged rather than
half-parsing, because a silently wrong hearing date is worse than no date. The API key is
never logged. Everything marked `live-key:` is still an assumption from the vendor's public
docs; the rest was checked against the live API on 2026-12-01.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
from datetime import date, datetime
from typing import Annotated, Any, Literal, Protocol

import httpx
from pydantic import BaseModel, BeforeValidator, Field, ValidationError

from app.core.config import settings

log = logging.getLogger(__name__)

ORDER_TIMEOUT_SECONDS = 300.0  # the vendor's stated ceiling for an order conversion

RefreshStatus = Literal["pending", "done", "failed"]


def _day(v: Any) -> Any:
    # Vendors send "2026-01-05" or "2026-01-05T00:00:00"; we only keep the day.
    return v[:10] if isinstance(v, str) and len(v) > 10 else (v or None)


Day = Annotated[date | None, BeforeValidator(_day)]


# ---- errors ---------------------------------------------------------------------------


class CourtProviderError(Exception):
    code = "PROVIDER_ERROR"
    billed = False

    def __init__(self, message: str = "", *, billed: bool | None = None):
        super().__init__(message or self.code)
        self.message = message or self.code
        if billed is not None:
            self.billed = billed


class CaseNotFound(CourtProviderError):
    code = "CASE_NOT_FOUND"  # not billed by the vendor; a refresh onboards the CNR


class OutOfCredits(CourtProviderError):
    code = "OUT_OF_CREDITS"


class RateLimited(CourtProviderError):
    code = "RATE_LIMITED"
    retry_after: int | None = None  # seconds, when the vendor sent a Retry-After (order PDFs do)


class AuthFailed(CourtProviderError):
    code = "AUTH_FAILED"


class ProviderDown(CourtProviderError):
    code = "PROVIDER_DOWN"


class FormatChanged(CourtProviderError):
    code = "FORMAT_CHANGED"


# ---- models ---------------------------------------------------------------------------


class ProviderParty(BaseModel):
    name: str
    role: str | None = None  # petitioner | respondent | ...
    advocate: str | None = None


class ProviderHearing(BaseModel):
    hearing_date: Day = None
    purpose: str | None = None
    judge: str | None = None
    business: str | None = None


class ProviderOrder(BaseModel):
    ref: str
    kind: str | None = None  # order | judgment | interim
    order_date: Day = None
    description: str | None = None


class ProviderCaseSummary(BaseModel):
    cnr: str
    court_level: str | None = None  # SC | HC | DC | TRIBUNAL
    court_name: str | None = None
    case_number: str | None = None
    case_type: str | None = None
    filing_year: int | None = None
    filing_date: Day = None
    parties: list[ProviderParty] = Field(default_factory=list)
    # Free with the search call. live-key: that v2 rows really carry them (docs say so); a
    # missing field is None and shows "Unavailable", never a guess.
    case_status: str | None = None
    registration_date: Day = None
    next_hearing_date: Day = None
    decision_date: Day = None
    # Plain "Act, s.138" strings from `actsAndSections`; empty when absent. Feeds the category agent.
    acts: list[str] = Field(default_factory=list)


class SearchPage(BaseModel):
    hits: list[ProviderCaseSummary]
    total_hits: int | None = None
    page: int = 1
    total_pages: int | None = None
    has_next: bool = False


class ProviderCase(ProviderCaseSummary):
    is_official_cnr: bool = True  # tribunals carry a vendor-generated id
    court_code: str | None = None
    title: str | None = None
    status: str | None = None
    stage: str | None = None
    last_hearing_date: Day = None
    disposal_type: str | None = None
    judges: list[str] = Field(default_factory=list)
    court_number: str | None = None
    advocates: list[str] = Field(default_factory=list)
    hearings: list[ProviderHearing] = Field(default_factory=list)
    orders: list[ProviderOrder] = Field(default_factory=list)
    linked_cases: list[str] = Field(default_factory=list)
    transfers: list[str] = Field(default_factory=list)
    service_details: list[str] | None = None  # usually empty on the vendor side
    provider_updated_at: datetime | None = None


class SearchQuery(BaseModel):
    litigants: list[str] = Field(default_factory=list)
    name_match_mode: Literal["all", "any", "phrase", "fuzzy"] = "all"
    case_numbers: list[str] = Field(default_factory=list)
    court_levels: list[str] = Field(default_factory=list)
    cnrs: list[str] = Field(default_factory=list)
    filed_from: date | None = None
    filed_to: date | None = None
    page_size: int = Field(default=50, ge=1, le=200)
    newest_first: bool = True


class CourtProvider(Protocol):
    name: str

    def get_case(self, cnr: str) -> ProviderCase: ...
    def refresh(self, cnr: str) -> None: ...
    def bulk_refresh(self, cnrs: list[str]) -> None: ...
    def bulk_refresh_status(self, cnrs: list[str]) -> dict[str, RefreshStatus]: ...
    def search(self, query: SearchQuery) -> list[ProviderCaseSummary]: ...
    def search_page(self, query: SearchQuery, page: int) -> SearchPage: ...
    def order_document(self, cnr: str, order_ref: str) -> tuple[bytes | None, str | None]: ...


# ---- parsing helpers (field names verified against the live API 2026-12-01) -----------


def _list(v: Any) -> list:
    if v is None:
        return []
    if not isinstance(v, list):
        raise FormatChanged("expected a list")
    return v


_TRIBUNAL_NAME = re.compile(
    r"\b(nclt|nclat|drt|drat|itat|cat|ngt|cestat|sat|aptel|tdsat|consumer|jagriti|tribunal|"
    r"national company law|debts recovery|appellate tribunal)\b", re.IGNORECASE)
_TRIBUNAL_CODE = re.compile(r"^(NCLT|NCLAD|NCLA|ITA|CES|JAG|NGT|DRT|DRA|CAT|SAT|APT)")
_HC_CODE = re.compile(r"^([A-Z]{0,3}HC|HCB|HB[A-Z]{2}|[A-Z]{2}CHC)", re.IGNORECASE)


def derive_court_level(code: str | None, name: str | None) -> str | None:
    """SC | HC | DC | TRIBUNAL from the court code/name; the vendor sends no level field.

    ponytail: prefix table from the codes seen in one search's facets (SCIN01, DLHC01,
    HCBM02, WBCHCO, NCLTMB0, ITAMBIT, CESMUSV, JAG...). live-key: other tribunal/HC codes and
    names are guesses; an unknown code falls to DC, so add its prefix here when one shows up.
    """
    code, name = (code or "").strip().upper(), (name or "").strip()
    if not code and not name:
        return None
    if code.startswith("SC") and code[2:4] == "IN" or re.search(r"supreme court", name, re.IGNORECASE):
        return "SC"
    if _TRIBUNAL_CODE.match(code) or _TRIBUNAL_NAME.search(name):
        return "TRIBUNAL"
    if _HC_CODE.match(code) or re.search(r"high court", name, re.IGNORECASE):
        return "HC"
    return "DC"


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _names(v: Any, role: str) -> list[dict]:
    return [{"name": n, "role": role} for n in _list(v) if isinstance(n, str) and n]


def _acts(v: Any) -> list[str]:
    """`actsAndSections` is a list of strings or of objects; never raises, [] when absent.
    live-key: the object key names are unverified, so the first text-looking value is taken."""
    out: list[str] = []
    for a in v if isinstance(v, list) else []:
        if isinstance(a, dict):
            text = [str(a[k]).strip() for k in ("act", "actName", "section", "sections") if a.get(k)]
            a = ", ".join(text) or next((a[k] for k in ("actAndSection", "name", "title", "description")
                                         if isinstance(a.get(k), str)), None)
        if isinstance(a, str) and a.strip():
            out.append(a.strip())
    return out


def _summary_fields(d: dict) -> dict:
    # Verified on the live key 2026-12-01: search rows and the case body share these names;
    # parties are flat name lists (no per-party advocate), there is no court level field.
    return {
        "cnr": d.get("cnr"),
        "court_name": d.get("courtName"),
        "court_level": derive_court_level(d.get("cnrCourtCode") or d.get("courtCode"), d.get("courtName")),
        "case_number": d.get("registrationNumber") or d.get("filingNumber"),
        "case_type": d.get("caseType"),
        "filing_year": d.get("filingYear") or (str(d.get("filingDate") or "")[:4] or None),
        "filing_date": d.get("filingDate"),
        "parties": _names(d.get("petitioners"), "petitioner") + _names(d.get("respondents"), "respondent"),
        "case_status": d.get("caseStatus"),
        "registration_date": d.get("registrationDate"),
        "next_hearing_date": d.get("nextHearingDate"),
        "decision_date": d.get("decisionDate"),
        "acts": _acts(d.get("actsAndSections")),
    }


def _parse_summary(d: Any) -> ProviderCaseSummary:
    if not isinstance(d, dict):
        raise FormatChanged("search hit is not an object")
    try:
        return ProviderCaseSummary(**_summary_fields(d))
    except ValidationError as exc:
        raise FormatChanged("search hit did not match the expected shape") from exc


def _parse_case(data: Any) -> ProviderCase:
    d = data.get("courtCaseData") if isinstance(data, dict) else None
    if not isinstance(d, dict):
        raise FormatChanged("case has no courtCaseData")
    info = data.get("entityInfo")
    business = {
        b.get("date"): b.get("business")
        for b in _list(d.get("businessOnDateEntries"))
        if isinstance(b, dict)
    }
    orders = [
        {"ref": o.get("orderUrl"), "kind": kind, "order_date": o.get("orderDate"),
         "description": o.get("description") or o.get("orderType")}
        for kind, key in (("interim", "interimOrders"), ("judgment", "judgmentOrders"))
        for o in _list(d.get(key))
        if isinstance(o, dict)
    ]
    try:
        return ProviderCase(
            **_summary_fields(d),
            court_code=d.get("cnrCourtCode"),
            status=d.get("caseStatus"),
            stage=d.get("purpose"),
            last_hearing_date=d.get("lastHearingDate"),
            disposal_type=d.get("disposalType"),
            judges=[str(j) for j in _list(d.get("judges"))],
            court_number=str(d["courtNo"]) if d.get("courtNo") is not None else None,
            advocates=[str(a) for a in _list(d.get("petitionerAdvocates")) + _list(d.get("respondentAdvocates"))],
            hearings=[
                {"hearing_date": h.get("hearingDate"), "purpose": h.get("purposeOfListing"),
                 "judge": h.get("judge"), "business": business.get(h.get("hearingDate"))}
                for h in _list(d.get("historyOfCaseHearings"))
                if isinstance(h, dict)
            ],
            orders=orders,
            linked_cases=[
                str(c["caseNumber"]) for c in _list(d.get("linkCases")) if isinstance(c, dict) and c.get("caseNumber")
            ],
            # live-key: shapes of tribunal bodies (isOfficialCnr), earlierCourtDetails (transfers)
            # and notices (service_details) are unverified; all were empty in the one probe.
            provider_updated_at=info.get("dateModified") if isinstance(info, dict) else None,
        )
    except ValidationError as exc:
        raise FormatChanged("case did not match the expected shape") from exc


# Verified 2026-12-01: a CNR never asked to refresh reads NOT_REQUESTED (nothing in flight).
_REFRESH_STATES: dict[str, RefreshStatus] = {
    "NOT_REQUESTED": "failed",
    "PENDING": "pending",  # live-key: other status words are assumed from the docs
    "QUEUED": "pending",
    "PROCESSING": "pending",
    "COMPLETED": "done",
    "SUCCESS": "done",
    "DONE": "done",
    "FAILED": "failed",
}


def _parse_refresh_status(data: Any) -> dict[str, RefreshStatus]:
    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise FormatChanged("refresh status has no results list")
    out: dict[str, RefreshStatus] = {}
    for r in rows:
        state = _REFRESH_STATES.get(str(r.get("status", "")).upper()) if isinstance(r, dict) else None
        if state is None or not r.get("cnr"):
            raise FormatChanged("refresh status row not understood")
        out[str(r["cnr"])] = state
    return out


# ---- live client ----------------------------------------------------------------------


class EcourtsIndiaProvider:
    name = "ecourtsindia"

    def __init__(
        self,
        api_key: str,
        base_url: str | None = None,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self._client = httpx.Client(
            base_url=(base_url or settings.ecourts_base_url).rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=timeout or settings.ecourts_timeout_seconds,
            transport=transport,
        )

    def _send(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            resp = self._client.request(method, path, **kw)
        except httpx.HTTPError as exc:  # timeouts, DNS, resets — never include the request (key)
            raise ProviderDown(f"court data service unreachable ({type(exc).__name__})") from exc
        s = resp.status_code
        if s == 404:
            raise CaseNotFound("case not found", billed=False)
        if s == 402:
            raise OutOfCredits("court data credits exhausted")
        if s == 429:
            exc = RateLimited("court data rate limit hit")
            ra = resp.headers.get("retry-after", "")
            exc.retry_after = int(ra) if ra.isdigit() else None  # only the order PDF call sends one
            raise exc
        if s in (401, 403):
            raise AuthFailed("court data key rejected")
        if s >= 500:
            raise ProviderDown(f"court data service error ({s})")
        if s >= 400:
            raise FormatChanged(f"unexpected status {s}")
        return resp

    def _data(self, resp: httpx.Response) -> Any:
        try:
            body = resp.json()
        except ValueError as exc:
            raise FormatChanged("body is not JSON") from exc
        if not isinstance(body, dict) or "data" not in body:
            raise FormatChanged("body has no data envelope")
        return body["data"]

    def get_case(self, cnr: str) -> ProviderCase:
        data = self._data(self._send("GET", f"case/{cnr}"))
        case = _parse_case(data)
        if case.cnr != cnr:
            raise FormatChanged("returned case is not the one asked for")
        return case

    def refresh(self, cnr: str) -> None:
        self._send("POST", f"case/{cnr}/refresh")

    def bulk_refresh(self, cnrs: list[str]) -> None:
        if not 2 <= len(cnrs) <= 50:
            raise ValueError("bulk refresh takes 2 to 50 CNRs")
        self._send("POST", "case/bulk-refresh", json={"cnrs": cnrs})

    def bulk_refresh_status(self, cnrs: list[str]) -> dict[str, RefreshStatus]:
        return _parse_refresh_status(
            self._data(self._send("POST", "case/bulk-refresh-status", json={"cnrs": cnrs}))
        )

    def search(self, query: SearchQuery) -> list[ProviderCaseSummary]:
        return self.search_page(query, 1).hits

    def search_page(self, query: SearchQuery, page: int = 1) -> SearchPage:
        # live-key: request names `page`, `sortBy`, filingDateFrom/To and courtLevels are from the
        # vendor's docs/examples (litigants, nameMatchMode, pageSize verified). filingDateTo is
        # never sent by discovery. No filingDateFrom unless the query sets one (daily run only).
        params: dict[str, Any] = {
            "pageSize": query.page_size, "page": page, "nameMatchMode": query.name_match_mode,
            "sortBy": "filingDate desc" if query.newest_first else "filingDate asc",
        }
        if query.litigants:
            params["litigants"] = query.litigants
        if query.case_numbers:
            params["caseNumbers"] = query.case_numbers
        if query.court_levels:
            params["courtLevels"] = query.court_levels
        if query.cnrs:
            params["cnrs"] = query.cnrs
        if query.filed_from:
            params["filingDateFrom"] = query.filed_from.isoformat()
        if query.filed_to:
            params["filingDateTo"] = query.filed_to.isoformat()
        data = self._data(self._send("GET", "v2/search", params=params))
        rows = data.get("results") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise FormatChanged("search has no results list")
        hits = [_parse_summary(r) for r in rows]
        total_hits, total_pages = _int(data.get("totalHits")), _int(data.get("totalPages"))
        has_next = data.get("hasNextPage")
        if not isinstance(has_next, bool):
            # Not sent: totalPages decides, else a full page means there may be more.
            has_next = page < total_pages if total_pages is not None else len(hits) == query.page_size
        return SearchPage(hits=hits, total_hits=total_hits, page=_int(data.get("page")) or page,
                          total_pages=total_pages, has_next=has_next)

    def order_document(self, cnr: str, order_ref: str) -> tuple[bytes | None, str | None]:
        """(pdf bytes, order text) from one paid call; (None, None) when the vendor has no such order.

        Verified live 2026-12-01: GET case/{cnr}/order-md/{filename} -> {"data": {"pdfBase64",
        "markdownContent"}}. The vendor says a conversion may take up to 300 s and answers 429
        TOO_MANY_CONVERSIONS with Retry-After; the 300 s timeout and the 429 handling are from its
        docs, not observed (live-key: timing).
        """
        try:
            resp = self._send("GET", f"case/{cnr}/order-md/{order_ref}", timeout=ORDER_TIMEOUT_SECONDS)
        except CaseNotFound:
            return None, None
        data = self._data(resp)
        if not isinstance(data, dict):
            raise FormatChanged("order has no body")
        b64, text = data.get("pdfBase64"), data.get("markdownContent")
        if (b64 is not None and not isinstance(b64, str)) or (text is not None and not isinstance(text, str)):
            raise FormatChanged("order body not understood")
        pdf = None
        if b64:
            try:
                pdf = base64.b64decode(b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise FormatChanged("order PDF is not base64") from exc
            if not pdf.startswith(b"%PDF"):
                raise FormatChanged("order file is not a PDF")
        return pdf, (text or None)


def get_court_provider() -> CourtProvider | None:
    """None when the go-live gate is off (mock included) or the live key is missing."""
    if not settings.court_sync_enabled:
        return None
    if settings.mock_ecourts:
        from app.integrations._ecourts_mock import MockCourtProvider

        return MockCourtProvider()
    if not settings.ecourts_api_key:
        return None
    return EcourtsIndiaProvider(settings.ecourts_api_key)
