"""Court-data spend (spec 018, FR-081..083): the month's cost read from the ledger, the budget
and alert thresholds an admin sets, and the once-per-month threshold alerts.

Spend never slows or pauses anything. The same record also holds the check schedule (auto_checks,
check_every_days, daily_window_days), which sync.schedule_due_checks reads.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import write_audit_log
from app.core.models import AdminSetting, AuditLog
from app.notices.alerts import alert_admins
from app.notices.court import policy
from app.notices.court.models import CourtProviderCall

SETTINGS_KEY = "notices.court_settings"
ALERT_ACTION = "court_spend.threshold_alerted"


def month_of(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m")


def _bounds(month: str) -> tuple[datetime, datetime]:
    y, m = map(int, month.split("-"))
    return datetime(y, m, 1, tzinfo=UTC), datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=UTC)


def get_settings(db: Session, org_id: str) -> dict:
    row = db.scalar(select(AdminSetting).where(AdminSetting.org_id == org_id, AdminSetting.key == SETTINGS_KEY))
    v = row.value if row is not None and isinstance(row.value, dict) else {}
    return {"monthly_budget_inr": v.get("monthly_budget_inr"),
            "alert_thresholds_pct": v.get("alert_thresholds_pct") or list(policy.DEFAULT_MONTHLY_ALERT_PCTS),
            # The schedule an admin sets on the Court data tab. Stored beside the budget; absent = the built-in numbers.
            "auto_checks": v.get("auto_checks", True),
            "check_every_days": v.get("check_every_days") or policy.DEFAULT_CHECK_EVERY_DAYS,
            "daily_window_days": v.get("daily_window_days") or policy.DEFAULT_DAILY_WINDOW_DAYS}


def save_settings(db: Session, org_id: str, value: dict) -> None:
    row = db.scalar(select(AdminSetting).where(AdminSetting.org_id == org_id, AdminSetting.key == SETTINGS_KEY))
    if row is None:
        db.add(AdminSetting(org_id=org_id, key=SETTINGS_KEY, value=value, is_secret=False))
    else:
        row.value = value


def month_spend(db: Session, org_id: str, month: str) -> dict:
    """{total_inr, by_purpose: [{purpose, calls, cost_inr}]}; refunds (negative rows) net off the cost."""
    start, end = _bounds(month)
    rows = db.execute(
        select(CourtProviderCall.purpose, func.coalesce(func.sum(CourtProviderCall.cost_inr), 0),
               func.coalesce(func.sum(CourtProviderCall.units).filter(CourtProviderCall.endpoint != "refund"), 0))
        .where(CourtProviderCall.org_id == org_id, CourtProviderCall.called_at >= start,
               CourtProviderCall.called_at < end)
        .group_by(CourtProviderCall.purpose).order_by(CourtProviderCall.purpose)
    ).all()
    by = [{"purpose": p, "calls": int(c), "cost_inr": round(float(cost), 2)} for p, cost, c in rows]
    return {"total_inr": round(sum(b["cost_inr"] for b in by), 2), "by_purpose": by}


def alerts_sent(db: Session, org_id: str, month: str) -> list[int]:
    rows = db.scalars(select(AuditLog).where(AuditLog.org_id == org_id, AuditLog.action == ALERT_ACTION)).all()
    return sorted({int(r.after["pct"]) for r in rows if (r.after or {}).get("month") == month})


def check_spend_thresholds(db: Session, org_id: str, *, now: datetime) -> list[int]:
    """Alert admins once per (month, threshold); returns those alerted now. No budget, no alert."""
    cfg = get_settings(db, org_id)
    budget = cfg["monthly_budget_inr"]
    if not budget:
        return []
    month = month_of(now)
    total = month_spend(db, org_id, month)["total_inr"]
    done = set(alerts_sent(db, org_id, month))
    fired: list[int] = []
    for pct in cfg["alert_thresholds_pct"]:
        if pct in done or total < budget * pct / 100:
            continue
        sent = alert_admins(
            db, org_id=org_id, event_type="notice.court_spend", key={"month": month, "pct": str(pct)},
            subject=f"Court data spend has reached {pct}% of this month's budget",
            body=f"Court data spend for {month} is INR {total:.2f}, {pct}% or more of the INR {budget:.2f} "
                 "budget. Court checks continue as normal.")
        if sent:
            write_audit_log(db, action=ALERT_ACTION, resource_type="court_sync", org_id=org_id,
                            after={"month": month, "pct": pct, "total_inr": total})
            fired.append(pct)
    return fired
