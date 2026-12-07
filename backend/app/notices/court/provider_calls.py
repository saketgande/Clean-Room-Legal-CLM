"""The only road from app/notices/court/* to the court-data provider.

Every call: gate check -> auth-block check -> rate caps (counted from ledger rows, so
they hold across workers) -> provider call -> one court_provider_call row. The provider's
typed errors are re-raised unchanged after the row is written.

Each ledger row is written and committed in its own short session, never the caller's:
a billed call must stay on the books (spend, FR-082) and in the rate counts even when the
caller rolls back, e.g. a case's transaction undone on FormatChanged. Caps are counted
through the caller's session; under Postgres read committed it sees those commits.
"""

import time
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.models import AdminSetting
from app.integrations.ecourts import (
    CourtProviderError,
    ProviderCase,
    ProviderCaseSummary,
    RateLimited,
    RefreshStatus,
    SearchPage,
    SearchQuery,
    get_court_provider,
)
from app.notices.court import policy
from app.notices.court.models import CourtProviderCall

PROVIDER_STATE_KEY = "notices.court_provider_state"
MAX_MINUTE_WAIT_SECONDS = 61.0


class CourtSyncOff(Exception):
    """The go-live gate is closed (or live with no key): no provider call is made."""


class ProviderBlocked(Exception):
    """The key was refused (401); no call until the key changes."""


def court_mode() -> Literal["live", "mock", "off"]:
    if not settings.court_sync_enabled:
        return "off"
    if settings.mock_ecourts:
        return "mock"
    return "live" if settings.ecourts_api_key else "off"


def is_blocked(db: Session, org_id: str) -> bool:
    row = db.execute(
        select(AdminSetting).where(
            AdminSetting.org_id == org_id, AdminSetting.key == PROVIDER_STATE_KEY
        )
    ).scalar_one_or_none()
    return bool(row and isinstance(row.value, dict) and row.value.get("blocked"))


def _price(endpoint: str) -> float:
    name = policy.BILLED_AS.get(endpoint, endpoint)
    return policy.PRICES[settings.ecourts_plan].get(name, 0.0)


class CourtCalls:
    def __init__(
        self,
        db: Session,
        org_id: str,
        *,
        purpose: str,
        court_case_id: str | None = None,
        sync_run_id: str | None = None,
        notice_id: str | None = None,
        legal_entity_id: str | None = None,
        ignore_block: bool = False,
    ):
        self.db = db
        self.org_id = org_id
        self.purpose = purpose
        self.court_case_id = court_case_id
        self.sync_run_id = sync_run_id
        self.notice_id = notice_id
        self.legal_entity_id = legal_entity_id
        self.ignore_block = ignore_block  # only the admin's provider check may call past an auth block

    # ---- gate + caps ------------------------------------------------------------

    def _provider(self):
        provider = get_court_provider() if court_mode() != "off" else None
        if provider is None:
            raise CourtSyncOff("court sync is off")
        if not self.ignore_block and is_blocked(self.db, self.org_id):
            raise ProviderBlocked("the court-data key was refused")
        return provider

    def _count_since(self, since: datetime) -> int:
        # Refund rows (negative cost) are not calls.
        return self.db.execute(
            select(func.coalesce(func.sum(CourtProviderCall.units), 0)).where(
                CourtProviderCall.org_id == self.org_id,
                CourtProviderCall.called_at >= since,
                CourtProviderCall.endpoint != "refund",
            )
        ).scalar_one()

    def _oldest_since(self, since: datetime) -> datetime | None:
        return self.db.execute(
            select(func.min(CourtProviderCall.called_at)).where(
                CourtProviderCall.org_id == self.org_id,
                CourtProviderCall.called_at >= since,
                CourtProviderCall.endpoint != "refund",
            )
        ).scalar_one()

    def _wait_for_cap(self, units: int) -> None:
        """Hour cap -> RateLimited (the caller defers). Minute cap -> sleep until it frees."""
        now = datetime.now(UTC)
        if self._count_since(now - timedelta(hours=1)) + units > settings.ecourts_rate_per_hour:
            raise RateLimited("hourly call cap reached")
        # ponytail: sleeps inside the tick's budget; a queue-and-resume would be the upgrade.
        waited = 0.0
        while waited < MAX_MINUTE_WAIT_SECONDS:
            now = datetime.now(UTC)
            window = now - timedelta(seconds=60)
            if self._count_since(window) + units <= settings.ecourts_rate_per_minute:
                return
            oldest = self._oldest_since(window)
            pause = (
                max(0.1, ((oldest + timedelta(seconds=60)) - now).total_seconds())
                if oldest
                else 1.0
            )
            time.sleep(pause)
            waited += pause
        raise RateLimited("per-minute call cap reached")

    # ---- ledger -----------------------------------------------------------------

    def _record(self, endpoint: str, *, units: int, billed: bool, error_code: str | None) -> None:
        # Own session on purpose (see module docstring). It writes no audit row, so it
        # never takes write_audit_log's advisory lock and cannot wait on the caller's.
        with SessionLocal() as ledger:
            ledger.add(
                CourtProviderCall(
                    org_id=self.org_id,
                    endpoint=endpoint,
                    purpose=self.purpose,
                    court_case_id=self.court_case_id,
                    sync_run_id=self.sync_run_id,
                    notice_id=self.notice_id,
                    legal_entity_id=self.legal_entity_id,
                    units=units,
                    error_code=error_code,
                    billed=billed,
                    cost_inr=round(_price(endpoint) * units, 4) if billed else 0,
                    called_at=datetime.now(UTC),
                )
            )
            ledger.commit()

    def _call(self, endpoint: str, fn, *args, units: int = 1, free: bool = False):
        provider = self._provider()
        self._wait_for_cap(units)
        try:
            result = getattr(provider, fn)(*args)
        except CourtProviderError as exc:
            self._record(endpoint, units=units, billed=exc.billed, error_code=exc.code)
            raise
        self._record(endpoint, units=units, billed=not free, error_code=None)
        return result

    # ---- the six provider methods -----------------------------------------------

    def get_case(self, cnr: str) -> ProviderCase:
        return self._call("case", "get_case", cnr)

    def refresh(self, cnr: str) -> None:
        return self._call("refresh", "refresh", cnr)

    def bulk_refresh(self, cnrs: list[str]) -> None:
        return self._call("bulk_refresh", "bulk_refresh", cnrs, units=max(1, len(cnrs)))

    def bulk_refresh_status(self, cnrs: list[str]) -> dict[str, RefreshStatus]:
        return self._call("bulk_refresh_status", "bulk_refresh_status", cnrs, units=1, free=True)

    def search(self, query: SearchQuery) -> list[ProviderCaseSummary]:
        return self._call("search", "search", query)

    def search_page(self, query: SearchQuery, page: int) -> SearchPage:
        # One ledger row (billed) per page, tagged with this call's purpose and entity.
        return self._call("search", "search_page", query, page)

    def order_document(self, cnr: str, order_ref: str) -> tuple[bytes | None, str | None]:
        return self._call("order", "order_document", cnr, order_ref)
