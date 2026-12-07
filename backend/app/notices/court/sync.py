"""The court tick (spec 018, FR-048, FR-055, FR-063, FR-066, FR-075).

One tick, one at a time (a session advisory lock in a key space of its own, held on a
dedicated connection so it survives the commits below). A check of a case is a
`court_sync_run` that walks queued -> refreshing -> reading -> done | failed:

  queued      refresh asked of the provider (bulk groups of <= 50, a single case alone)
  refreshing  polled (free) each tick; pending past REFRESH_WAIT_MINUTES -> REFRESH_TIMEOUT
  reading     get_case -> apply_case_record, one transaction per case

Nothing waits inside a worker: a run that is still refreshing is left for the next tick
(the task re-dispatches itself with a short countdown while any pend).

Every state change is committed BEFORE the provider call that references the run: the spend
ledger writes its row on its own session and needs the run / case rows visible (FK).

T021 adds diffing + alerts inside `apply_case_record` (marked below); T022 the failure
bookkeeping in `_fail_run`; T023 spend checks and the schedule; T024 order texts.
"""

from __future__ import annotations

import hashlib
import logging
import time
from datetime import date, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.audit import write_audit_log
from app.core.config import settings
from app.core.database import engine, new_uuid, utcnow
from app.core.models import AdminSetting
from app.integrations.ecourts import CaseNotFound, CourtProviderError, ProviderCase, RateLimited
from app.notices import hearings, history
from app.notices.alerts import alert, alert_admins
from app.notices.court import policy, spend
from app.notices.court.matching import _order_kind, process_pending_matches
from app.notices.court.models import (
    CourtCase,
    CourtCaseChange,
    CourtCaseOrder,
    CourtProviderCall,
    CourtSyncRun,
)
from app.notices.court.orders import fetch_new_order_texts
from app.notices.court.provider_calls import (
    PROVIDER_STATE_KEY,
    CourtCalls,
    CourtSyncOff,
    ProviderBlocked,
    _price,
    court_mode,
    is_blocked,
)
from app.notices.deadlines import court_record_label, upsert_hearing_deadline
from app.notices.models import Notice, NoticeCourtFact, NoticeDeadline
from app.organizations.models import Organization

log = logging.getLogger(__name__)

TICK_LOCK_SPACE = 90918  # advisory-lock key space of the court tick (audit chain / sweeps use others)
GATE_KEY = "notices.court_sync_gate"
# CourtCalls purposes by run trigger; both a "match" run and the rest map to themselves.
_PURPOSE = {"schedule": "schedule", "manual": "manual", "final_check": "final_check",
            "link": "link", "match": "match"}
# Case columns copied from the provider record (parties and the rest of the record are JSON).
_COLUMNS = (
    "is_official_cnr", "court_level", "court_name", "court_code", "case_number", "case_type",
    "filing_year", "filing_date", "title", "status", "stage", "disposal_type",
    "next_hearing_date", "last_hearing_date", "decision_date", "judges", "advocates",
    "court_number", "provider_updated_at",
)


# ---- gate ---------------------------------------------------------------------------


def record_gate_state(db: Session, org_id: str) -> None:
    """Remember the gate's mode; audit `court_sync.gate_changed` when it differs from last time."""
    mode = court_mode()
    now = {"enabled": mode != "off", "mode": mode}
    row = db.scalar(select(AdminSetting).where(AdminSetting.org_id == org_id, AdminSetting.key == GATE_KEY))
    before = None
    if row is not None and isinstance(row.value, dict):
        before = {k: row.value.get(k) for k in ("enabled", "mode")}
        if before == now:
            return
    value = {**now, "observed_at": utcnow().isoformat()}
    if row is None:
        db.add(AdminSetting(org_id=org_id, key=GATE_KEY, value=value, is_secret=False))
    else:
        row.value = value
    if before is not None:
        write_audit_log(db, action="court_sync.gate_changed", resource_type="court_sync",
                        org_id=org_id, before=before, after={**now, "environment": settings.environment})
    db.commit()


# ---- applying a record --------------------------------------------------------------


def _json(v):
    return v.isoformat() if isinstance(v, (date, datetime)) else v


def _open_notices(db: Session, case_id: str) -> list[Notice]:
    """Notices still working this case (closed and Not ours are both `closed`)."""
    return list(db.scalars(select(Notice).where(
        Notice.court_case_id == case_id, Notice.status != "closed", Notice.deleted_at.is_(None))))


def diff_records(case: CourtCase, record: ProviderCase) -> list[tuple[str, object, object, str | None]]:
    """(field, old, new, alert kind) for every difference between the stored case and the
    provider's record. Only hearing / order / status / stage alert (FR-071); a judge's name,
    a court number or the parties change the history and nothing else. New orders are added by
    the caller (they need rows). `provider_updated_at` is a stamp, not a change."""
    out: list[tuple[str, object, object, str | None]] = []
    for c in _COLUMNS:
        old, new = getattr(case, c), getattr(record, c)
        if c == "provider_updated_at" or old == new:
            continue
        kind = {"next_hearing_date": "hearing" if new is not None else None, "status": "status",
                "stage": "stage", "disposal_type": "status" if new else None}.get(c)
        out.append((c, _json(old), _json(new), kind))
    parties = [p.model_dump() for p in record.parties]
    if (case.parties or []) != parties:
        out.append(("parties", case.parties, parties, None))
    seen = (case.record or {}).get("transfers") or []
    if any(t not in seen for t in record.transfers):
        out.append(("transfers", seen, record.transfers, "status"))
    return out


_ALERT_SUBJECT = {
    "hearing": "Next hearing {what}", "order": "New order on {what}",
    "status": "Case status changed on {what}", "stage": "Case stage changed on {what}",
}


def _alert_owners(db: Session, case: CourtCase, ch: CourtCaseChange, kind: str, notices: list[Notice]) -> None:
    what = case.case_number or case.provider_case_id
    subject = _ALERT_SUBJECT[kind].format(what=what)
    if kind == "hearing" and ch.new_value:
        subject = f"Next hearing set for {ch.new_value} ({what})"
    for n in notices:
        if n.owner_user_id and alert(
            db, org_id=case.org_id, user_id=n.owner_user_id, notice=n, event_type=f"notice.court_{kind}",
            subject=subject, due=case.next_hearing_date if kind == "hearing" else None,
            key={"change_id": ch.id},
        ):
            ch.alerted_at = utcnow()  # FR-072: the same row, the same transaction


def _retire_manual_facts(db: Session, case: CourtCase, record: ProviderCase, run: CourtSyncRun,
                         now: datetime) -> None:
    """FR-084/085: a court value for a field a person typed in replaces it. The fact is kept
    (replaced_at / replaced_by_run_id), so the panel label flips to the court record and the
    typed value stays in history. A field the court leaves empty keeps its manual fact."""
    notices = {n.id: n for n in _open_notices(db, case.id)}
    if not notices:
        return
    for f in db.scalars(select(NoticeCourtFact).where(
            NoticeCourtFact.notice_id.in_(list(notices)), NoticeCourtFact.replaced_at.is_(None),
            NoticeCourtFact.field != "order")):
        if getattr(record, f.field, None) in (None, ""):
            continue
        f.replaced_at, f.replaced_by_run_id = now, run.id
        n = notices[f.notice_id]
        history.record(db, n, action="notice.court.fact_replaced", kind="court_fact_replaced",
                       actor_user_id=None, body=f"The court record now gives {f.field}; the typed-in value was replaced.",
                       data={"field": f.field, "typed": f.value, "run_id": run.id})
        if f.field == "next_hearing_date":  # the person's deadline gives way to the court's
            upsert_hearing_deadline(
                db, n, due=record.next_hearing_date, source_kind="court_record",
                source_label=court_record_label(record.provider_updated_at, now), court_case_id=case.id,
                provider_updated_at=record.provider_updated_at, fetched_at=now)


def apply_case_record(
    db: Session, case: CourtCase, record: ProviderCase, run: CourtSyncRun, *, baseline: bool
) -> list:
    """Write the provider's record onto the case (caller commits, one transaction per case).

    Order matters: diff against the stored copy, write change rows, move hearing deadlines,
    alert, and only then overwrite. `baseline` (a link run): the first look, so nothing is
    recorded as a change or alerted, and orders found are marked baseline (never fetched).
    Returns the change rows written.
    """
    now = utcnow()
    diffs = diff_records(case, record)
    known = set(db.scalars(select(CourtCaseOrder.provider_order_ref).where(
        CourtCaseOrder.court_case_id == case.id)))
    new_orders = [o for o in record.orders if o.ref not in known]
    rows: list[CourtCaseChange] = []
    if not baseline:
        for field, old, new, kind in diffs:
            rows.append(CourtCaseChange(
                org_id=case.org_id, court_case_id=case.id, sync_run_id=run.id, field=field, old_value=old,
                new_value=new, source="court_record", provider_updated_at=record.provider_updated_at,
                fetched_at=now, alert_kind=kind))
        for o in new_orders:
            rows.append(CourtCaseChange(
                org_id=case.org_id, court_case_id=case.id, sync_run_id=run.id, field="orders", old_value=None,
                new_value={"ref": o.ref, "kind": _order_kind(o.kind), "order_date": _json(o.order_date)},
                source="court_record", provider_updated_at=record.provider_updated_at, fetched_at=now,
                alert_kind="order"))
        db.add_all(rows)
        db.flush()
        notices = _open_notices(db, case.id)
        if any(d[0] == "next_hearing_date" for d in diffs):
            for n in notices:
                upsert_hearing_deadline(
                    db, n, due=record.next_hearing_date, source_kind="court_record",
                    source_label=court_record_label(record.provider_updated_at, now), court_case_id=case.id,
                    provider_updated_at=record.provider_updated_at, fetched_at=now)
        for ch in rows:
            if ch.alert_kind:
                _alert_owners(db, case, ch, ch.alert_kind, notices)
    old_next = case.next_hearing_date
    for c in _COLUMNS:
        setattr(case, c, getattr(record, c))
    case.parties = [p.model_dump() for p in record.parties]
    case.record = record.model_dump(mode="json")
    if record.disposal_type and case.disposed_on is None:
        case.disposed_on = record.decision_date or now.date()
    elif not record.disposal_type and case.disposed_on is not None:  # reopened: back to normal checks
        case.disposed_on, case.final_checks_done = None, 0
        if case.stopped_reason == "disposed":
            case.check_frequency, case.stopped_reason = "daily", None
    _retire_manual_facts(db, case, record, run, now)
    hearings.sync_from_case(db, case, None if baseline else old_next)
    for o in new_orders:
        db.add(CourtCaseOrder(
            org_id=case.org_id, court_case_id=case.id, provider_order_ref=o.ref, kind=_order_kind(o.kind),
            order_date=o.order_date, description=o.description, first_seen_run_id=run.id,
            baseline=baseline, text_state="skipped" if baseline else "pending",
            deadline_state="skipped" if baseline else "pending"))
    changed = {d[0] for d in diffs} | ({"orders"} if new_orders else set())
    run.fields_changed = sorted(changed)
    run.result = "updated" if changed and not baseline else "unchanged"
    case.last_checked_at = case.last_success_at = now
    case.sync_state, case.consecutive_failures, case.last_error_code = "ok", 0, None
    return rows


# ---- the schedule -------------------------------------------------------------------


def _needs_daily(db: Session, case: CourtCase, notices: list[Notice], today: date,
                 window_days: int = policy.DEFAULT_DAILY_WINDOW_DAYS) -> bool:
    """FR-066: hearing within the window (or already past), no next date, an order deadline within
    the window on any open notice, or the last check failed. The window is 7 days unless an admin changed it."""
    soon = today + timedelta(days=window_days)
    if case.next_hearing_date is None or case.next_hearing_date <= soon:
        return True
    if case.last_error_code or case.sync_state in ("failing", "not_verified"):
        return True
    return bool(db.scalar(select(NoticeDeadline.id).where(
        NoticeDeadline.notice_id.in_([n.id for n in notices]), NoticeDeadline.kind == "order",
        NoticeDeadline.due_date <= soon, NoticeDeadline.superseded_at.is_(None),
        NoticeDeadline.cancelled_at.is_(None)).limit(1)))


def _enqueue(db: Session, case: CourtCase, trigger: str) -> bool:
    """A queued run, unless the case already has one in flight (the unique index decides)."""
    res = db.execute(pg_insert(CourtSyncRun).values(
        id=new_uuid(), org_id=case.org_id, court_case_id=case.id, trigger=trigger, status="queued",
        queued_at=utcnow(), fields_changed=[], cost_inr=0, refetch_requested=False,
        created_at=utcnow(), updated_at=utcnow(),
    ).on_conflict_do_nothing(index_elements=["court_case_id"],
                             index_where=text("status IN ('queued','refreshing','reading')")))
    return bool(res.rowcount)


def schedule_due_checks(db: Session, org_id: str, *, today: date) -> dict:
    """Queue the checks due today (the beat task calls this at 01:00 UTC; caller commits)."""
    out = {"queued": 0, "final_checks": 0, "stopped": 0, "stale": 0}
    cfg = spend.get_settings(db, org_id)
    if not cfg["auto_checks"]:  # an admin paused the schedule: Refresh and the case page still work
        return out
    every, stale_after = cfg["check_every_days"], policy.stale_days(cfg["check_every_days"])
    cases = db.scalars(select(CourtCase).where(CourtCase.org_id == org_id).order_by(CourtCase.created_at)).all()
    for case in cases:
        notices = _open_notices(db, case.id)
        if case.check_frequency == "stopped":
            if case.stopped_reason == "no_open_notices" and notices:  # a notice was linked again
                case.check_frequency, case.stopped_reason = "daily", None
            else:
                continue
        if not notices:
            case.check_frequency, case.stopped_reason = "stopped", "no_open_notices"
            out["stopped"] += 1
            continue
        if case.disposed_on is not None:
            gap = policy.FINAL_CHECK_DAYS[min(case.final_checks_done, 1)]
            if today >= case.disposed_on + timedelta(days=gap) and _enqueue(db, case, "final_check"):
                case.final_checks_done += 1
                out["final_checks"] += 1
                if case.final_checks_done >= len(policy.FINAL_CHECK_DAYS):
                    case.check_frequency, case.stopped_reason = "stopped", "disposed"
                    out["stopped"] += 1
            continue
        daily = _needs_daily(db, case, notices, today, cfg["daily_window_days"])
        case.check_frequency = "daily" if daily else "weekly"
        seen = case.last_checked_at.date() if case.last_checked_at else None
        due = seen is None or (today - seen).days >= (1 if daily else every)
        if due and _enqueue(db, case, "schedule"):
            out["queued"] += 1
        if case.sync_state == "ok" and case.last_success_at is not None and (
                today - case.last_success_at.date()).days > stale_after[case.check_frequency]:
            case.sync_state = "stale"
            stamp = case.last_success_at.isoformat()
            for n in notices:  # once per (case, last good check): the key is the stamp
                if n.owner_user_id and alert(
                    db, org_id=org_id, user_id=n.owner_user_id, notice=n, event_type="notice.court_stale",
                    subject=f"Court data for {case.case_number or case.provider_case_id} may be out of date",
                    due=None, key={"court_case_id": case.id, "last_success_at": stamp},
                ):
                    out["stale"] += 1
    return out


# ---- run bookkeeping ----------------------------------------------------------------


def _owner_alert(db: Session, case: CourtCase, run: CourtSyncRun, event: str, subject: str) -> None:
    for n in _open_notices(db, case.id):
        if n.owner_user_id:
            alert(db, org_id=case.org_id, user_id=n.owner_user_id, notice=n, event_type=event,
                  subject=subject, due=None, key={"court_case_id": case.id, "run_id": run.id})


def _block_provider(db: Session, org_id: str) -> None:
    """A refused key: no call until an admin checks the provider (T023 clears this)."""
    value = {"blocked": "auth", "blocked_at": utcnow().isoformat(),
             "key_fingerprint": hashlib.sha256((settings.ecourts_api_key or "").encode()).hexdigest()[:8]}
    row = db.scalar(select(AdminSetting).where(AdminSetting.org_id == org_id, AdminSetting.key == PROVIDER_STATE_KEY))
    if row is None:
        db.add(AdminSetting(org_id=org_id, key=PROVIDER_STATE_KEY, value=value, is_secret=False))
    else:
        row.value = value
    write_audit_log(db, action="court_sync.provider_blocked", resource_type="court_sync", org_id=org_id,
                    after={"reason": "auth"})


# Codes that are the provider's or account's problem, not this case's: they never count toward
# the case's three strikes.
_ACCOUNT_CODES = ("OUT_OF_CREDITS", "AUTH_FAILED", "FORMAT_CHANGED")
STOP_CODES = ("OUT_OF_CREDITS", "AUTH_FAILED")  # every later call would fail the same way


def _fail_run(db: Session, run: CourtSyncRun, code: str, message: str) -> None:
    """End a run as failed and do the case-side bookkeeping (FR-075..079). Never touches the
    stored record or values: the last good data stays as it was."""
    run.status, run.result, run.error_code, run.error_message = "failed", "failed", code, message
    run.finished_at = utcnow()
    case = db.get(CourtCase, run.court_case_id)
    if case is not None:
        case.last_checked_at, case.last_error_code = run.finished_at, code
        what = case.case_number or case.provider_case_id
        day = {"day": run.finished_at.date().isoformat()}
        if code == "CASE_NOT_FOUND":  # a refresh and one more look already happened
            case.sync_state = "not_verified"
            _owner_alert(db, case, run, "notice.court_not_verified",
                         f"Court case {what} could not be found at the court-data service")
        elif code not in _ACCOUNT_CODES:
            case.consecutive_failures += 1
            case.sync_state = "failing"
            if case.consecutive_failures >= policy.FAILURES_BEFORE_NOT_VERIFIED:
                case.sync_state = "not_verified"
                _owner_alert(db, case, run, "notice.court_not_verified",
                             f"Court case {what} could not be checked {case.consecutive_failures} times in a row")
        elif code == "OUT_OF_CREDITS":
            case.sync_state = "stale"
            alert_admins(db, org_id=run.org_id, event_type="notice.court_provider_credits",
                         subject="Court-data credits are used up",
                         body="The court-data service refused a check for lack of credits. "
                              "Cases stay on their last good data until credits are added.", key=day)
        elif code == "AUTH_FAILED":
            _block_provider(db, run.org_id)
            alert_admins(db, org_id=run.org_id, event_type="notice.court_provider_auth",
                         subject="The court-data key was refused",
                         body="Court checks are stopped. Check the key, then use Check provider in Admin.", key=day)
        else:  # FORMAT_CHANGED: nothing was saved; someone has to look at the integration
            alert_admins(db, org_id=run.org_id, event_type="notice.court_provider_format",
                         subject="The court-data service changed its answer format",
                         body=f"A case record could not be read ({message}). Nothing was saved.",
                         key={**day, "code": code})
    db.commit()


def _backoff(db: Session, call, *args):
    """Run a provider call; the provider's own 429 waits for the next minute and tries again.
    Three in one tick stop the tick's calls (the caller sees RateLimited). Our own caps
    ("... cap reached") are not the provider's and are never slept on here."""
    hits = db.info.setdefault("court_429", 0)
    while True:
        try:
            return call(*args)
        except RateLimited as exc:
            if "cap" in exc.message or hits >= 3:
                raise
            hits += 1
            db.info["court_429"] = hits
            time.sleep(60 - utcnow().second)


def _finish_run(db: Session, run: CourtSyncRun) -> None:
    run.status, run.finished_at = "done", utcnow()
    spent = sum(c or 0 for c in db.scalars(select(CourtProviderCall.cost_inr).where(
        CourtProviderCall.sync_run_id == run.id)))
    run.cost_inr = float(run.cost_inr or 0) + float(spent)
    for n in _open_notices(db, run.court_case_id):  # the notice timeline shows every check (FR-074)
        history.record(db, n, action="notice.court_checked", kind="court_checked", actor_user_id=None,
                       body=f"Court record checked: {run.result}.",
                       data={"run_id": run.id, "result": run.result, "fields_changed": run.fields_changed})
    write_audit_log(db, action="court_case.checked", resource_type="court_case", resource_id=run.court_case_id,
                    org_id=run.org_id, metadata={"run_id": run.id, "trigger": run.trigger,
                                                 "result": run.result, "cost_inr": run.cost_inr,
                                                 "fields_changed": run.fields_changed})


def _chunks(items: list, n: int):
    for i in range(0, len(items), n):
        yield items[i:i + n]


# ---- the three stages ---------------------------------------------------------------


def _request_refreshes(db: Session, org_id: str, until: float) -> int:
    """queued -> refreshing. Returns how many refreshes were asked."""
    runs = db.scalars(select(CourtSyncRun).where(
        CourtSyncRun.org_id == org_id, CourtSyncRun.status == "queued").order_by(CourtSyncRun.queued_at)).all()
    asked = 0
    by_trigger: dict[str, list[CourtSyncRun]] = {}
    for r in runs:
        by_trigger.setdefault(r.trigger, []).append(r)
    for trigger, group in by_trigger.items():
        for chunk in _chunks(group, policy.BULK_MAX):
            if time.monotonic() >= until:
                return asked
            cases = {r.id: db.get(CourtCase, r.court_case_id) for r in chunk}
            now = utcnow()
            for r in chunk:  # committed first: the ledger row references the run
                r.started_at = r.started_at or now
            db.commit()
            single = len(chunk) == 1
            calls = CourtCalls(
                db, org_id, purpose=_PURPOSE[trigger], court_case_id=chunk[0].court_case_id if single else None,
                sync_run_id=chunk[0].id if single else None)
            try:
                if single:
                    _backoff(db, calls.refresh, cases[chunk[0].id].provider_case_id)
                else:
                    _backoff(db, calls.bulk_refresh, [cases[r.id].provider_case_id for r in chunk])
            except RateLimited:
                log.info("court refresh deferred: call cap reached")
                return asked
            except (CourtSyncOff, ProviderBlocked):
                return asked
            except CourtProviderError as exc:
                for r in chunk:  # nothing uncommitted here: the run states were committed above
                    _fail_run(db, r, exc.code, exc.message)
                if exc.code in STOP_CODES:
                    return asked
                continue
            now = utcnow()
            share = 0 if single else float(_price("refresh"))  # a single call is on its own ledger row
            for r in chunk:
                r.status, r.refresh_requested_at = "refreshing", now
                r.cost_inr = float(r.cost_inr or 0) + share
            db.commit()
            asked += len(chunk)
    return asked


def _poll_refreshes(db: Session, org_id: str) -> int:
    """refreshing -> reading | failed. Returns how many are still pending."""
    runs = db.scalars(select(CourtSyncRun).where(
        CourtSyncRun.org_id == org_id, CourtSyncRun.status == "refreshing")).all()
    pending = 0
    for chunk in _chunks(list(runs), policy.BULK_MAX):
        cnr_of = {r.id: db.get(CourtCase, r.court_case_id).provider_case_id for r in chunk}
        try:
            states = CourtCalls(db, org_id, purpose=_PURPOSE[chunk[0].trigger]).bulk_refresh_status(
                list(cnr_of.values()))
        except (CourtProviderError, CourtSyncOff, ProviderBlocked):
            states = {}  # cannot ask now: still pending, and the timeout below still applies
        deadline = utcnow() - timedelta(minutes=policy.REFRESH_WAIT_MINUTES)
        for r in chunk:
            state = states.get(cnr_of[r.id], "pending")
            if state == "done":
                r.status = "reading"
                db.commit()
            elif state == "failed":
                _fail_run(db, r, "PROVIDER_DOWN", "The court-data service could not refresh this case.")
            elif (r.refresh_requested_at or r.queued_at) <= deadline:
                _fail_run(db, r, "REFRESH_TIMEOUT", "The court-data service did not finish refreshing in time.")
            else:
                pending += 1
    return pending


def _read_runs(db: Session, org_id: str, until: float) -> int:
    """reading -> done | failed, one transaction per case. Returns how many were read."""
    ids = db.scalars(select(CourtSyncRun.id).where(
        CourtSyncRun.org_id == org_id, CourtSyncRun.status == "reading").order_by(CourtSyncRun.queued_at)).all()
    read = 0
    for rid in ids:
        if time.monotonic() >= until:
            break
        run = db.get(CourtSyncRun, rid)
        case = db.get(CourtCase, run.court_case_id)
        calls = CourtCalls(db, org_id, purpose=_PURPOSE[run.trigger], court_case_id=case.id, sync_run_id=run.id)
        try:
            record = _backoff(db, calls.get_case, case.provider_case_id)
            apply_case_record(db, case, record, run, baseline=run.trigger == "link")
            _finish_run(db, run)
            db.commit()
            read += 1
        except (CourtSyncOff, ProviderBlocked):
            db.rollback()
            break
        except RateLimited:
            db.rollback()
            break
        except CaseNotFound as exc:
            db.rollback()
            run = db.get(CourtSyncRun, rid)
            if run.refetch_requested:  # asked the court to look again already: now it is not verified
                _fail_run(db, run, exc.code, exc.message)
            else:  # FR-076: one refresh, one more read; the refresh onboards a CNR the vendor lacked
                run.refetch_requested, run.status = True, "queued"
                db.commit()
        except CourtProviderError as exc:
            db.rollback()
            _fail_run(db, db.get(CourtSyncRun, rid), exc.code, exc.message)
            if exc.code in STOP_CODES:
                break
        except Exception:
            log.exception("court read failed for run %s", rid)
            db.rollback()
            _fail_run(db, db.get(CourtSyncRun, rid), "INTERNAL", "The court record could not be saved.")
    return read


# ---- the tick -----------------------------------------------------------------------


def _tick_org(db: Session, org_id: str, until: float) -> dict:
    record_gate_state(db, org_id)
    db.info.pop("court_429", None)
    if court_mode() == "off" or is_blocked(db, org_id):
        return {"skipped": "gate_closed" if court_mode() == "off" else "blocked", "pending": 0}
    matched = process_pending_matches(db, org_id, until=until)
    asked = _request_refreshes(db, org_id, until)
    pending = _poll_refreshes(db, org_id)
    read = _read_runs(db, org_id, until)
    fetched = fetch_new_order_texts(db, org_id, until=until)
    spend.check_spend_thresholds(db, org_id, now=utcnow())
    return {"matched": matched, "refreshes_asked": asked, "pending": pending, "read": read, "orders_fetched": fetched}


def run_tick(db: Session) -> dict:
    """One single-flight pass over every org. `pending` > 0 asks the caller to come back soon."""
    if db.get_bind().dialect.name != "postgresql":
        return _tick(db)
    # A dedicated connection: the lock is the connection's, and the session's commits
    # would otherwise hand its connection back to the pool with the lock still on it.
    with engine.connect() as lock_conn:
        got = lock_conn.execute(text("SELECT pg_try_advisory_lock(:s, 0)"), {"s": TICK_LOCK_SPACE}).scalar()
        if not got:
            return {"skipped": "locked", "pending": 0}
        try:
            return _tick(db)
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:s, 0)"), {"s": TICK_LOCK_SPACE})
            lock_conn.commit()


def _tick(db: Session) -> dict:
    until = time.monotonic() + policy.TICK_BUDGET_SECONDS
    out: dict = {"orgs": 0, "pending": 0, "refreshes_asked": 0}
    for org_id in db.scalars(select(Organization.id)).all():
        try:
            res = _tick_org(db, org_id, until)
        except Exception:
            log.exception("court tick failed for org %s", org_id)
            db.rollback()
            continue
        out["orgs"] += 1
        out["pending"] += res.get("pending", 0)
        out["refreshes_asked"] += res.get("refreshes_asked", 0)
    return out
