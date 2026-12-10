"""Portfolio for people who can see every case (spec 018 A5.16). Read-only; reuses the boards' filters and
expressions so a count here equals the list it links to."""

from __future__ import annotations

from datetime import date

from sqlalchemy import Integer, cast, exists, func, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.notices import access, boards, case_status
from app.notices import schemas as s
from app.notices.court.models import CourtCase
from app.notices.exec_schemas import Portfolio
from app.notices.models import Notice, NoticeHearing
from app.parties.models import LegalEntity

TOP_COURTS, HIGH_RISK_MAX, DECISIONS_MAX, QUARTERS = 8, 50, 50, 8
RESULTS = ("in_favour", "against", "partly", "neutral")


def _joined(*cols):
    return select(*cols).select_from(Notice).outerjoin(CourtCase, CourtCase.id == Notice.court_case_id)


def matrix(db: Session, vis, *conds) -> list[dict]:
    rows: dict = {}
    for dept, risk, n in db.execute(_joined(Notice.department, Notice.risk, func.count()).where(vis, *conds)
                                    .group_by(Notice.department, Notice.risk)):
        r = rows.setdefault(dept, {"department": dept, "high": 0, "medium": 0, "low": 0, "none": 0})
        r[risk or "none"] += n
    return sorted(rows.values(), key=lambda r: (r["department"] is None, r["department"] or ""))


def by_entity(db: Session, vis, *conds) -> list[s.CountRow]:
    out = [s.CountRow(key=k, label=name or "Not set", count=n) for k, name, n in db.execute(
        _joined(Notice.legal_entity_id, LegalEntity.name, func.count())
        .outerjoin(LegalEntity, LegalEntity.id == Notice.legal_entity_id).where(vis, *conds)
        .group_by(Notice.legal_entity_id, LegalEntity.name))]
    return sorted(out, key=lambda r: (r.key is None, -r.count, r.label))


def by_court(db: Session, vis, *conds) -> list[s.CountRow]:
    court = func.coalesce(CourtCase.court_name, Notice.court_name)
    out = [s.CountRow(key=k, label=k or "Not set", count=n) for k, n in db.execute(
        _joined(court, func.count()).where(vis, *conds).group_by(court))]
    return sorted(out, key=lambda r: (r.key is None, -r.count, r.label))[:TOP_COURTS]


def high_risk(db: Session, user: User) -> list[s.CaseRow]:
    # ponytail: current open high-risk cases, also for a past quarter's report; snapshot if that matters.
    return boards.cases(db, user, s.CaseListParams(
        risk="high", state="active", sort="risk", page_size=HIGH_RISK_MAX)).items


def _qkey(col):
    return func.extract("year", col) * 10 + func.extract("quarter", col)


def quarter_label(d: date) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def last_quarters(today: date, n: int = QUARTERS) -> list[str]:
    y, q = today.year, (today.month - 1) // 3
    out = []
    for _ in range(n):
        out.append(f"{y}-Q{q + 1}")
        y, q = (y - 1, 3) if q == 0 else (y, q - 1)
    return out[::-1]


def trend(db: Session, vis, today: date) -> list[dict]:
    labels = last_quarters(today)
    rows = {q: {"quarter": q, "new": 0, "decided": 0, **dict.fromkeys(RESULTS, 0), "not_recorded": 0}
            for q in labels}

    def k(v) -> str | None:  # 20264 -> "2026-Q4"
        return f"{int(v) // 10}-Q{int(v) % 10}" if v is not None else None

    filed, decided = case_status.filed_on_expr(), case_status.decided_on_expr()
    qf = cast(_qkey(filed), Integer)
    for q, n in db.execute(_joined(qf, func.count()).where(vis).group_by(qf)):
        if k(q) in rows:
            rows[k(q)]["new"] = n
    ruled = exists().where(NoticeHearing.notice_id == Notice.id, NoticeHearing.result.is_not(None))
    qd = cast(_qkey(decided), Integer)
    for q, n, unrecorded in db.execute(_joined(qd, func.count(), func.count().filter(~ruled))
                                       .where(vis, decided.is_not(None)).group_by(qd)):
        if k(q) in rows:
            rows[k(q)]["decided"], rows[k(q)]["not_recorded"] = n, unrecorded
    qh = cast(_qkey(NoticeHearing.hearing_date), Integer)
    for q, result, n in db.execute(
            select(qh, NoticeHearing.result, func.count()).join(Notice, Notice.id == NoticeHearing.notice_id)
            .where(vis, NoticeHearing.result.is_not(None)).group_by(qh, NoticeHearing.result)):
        if k(q) in rows and result in RESULTS:
            rows[k(q)][result] = n
    return [rows[q] for q in labels]


def decisions_waiting(db: Session, user: User) -> list[s.ActionItem]:
    items, _ = boards._actions(db, user, "all")
    return [a for a in items if a.kind in ("decision", "approval")][:DECISIONS_MAX]


def build(db: Session, user: User, period: case_status.PeriodLit = "90d") -> Portfolio:
    access.require_queue_access(db, user)  # 403 without notice:read
    vis, today = access.visible_filter(db, user), case_status.local_today()
    open_ = Notice.status != "closed"
    return Portfolio(
        period=period, matrix=matrix(db, vis, open_), by_entity=by_entity(db, vis, open_),
        by_court=by_court(db, vis, open_), high_risk=high_risk(db, user),
        decisions=decisions_waiting(db, user), trend=trend(db, vis, today),
        quality=boards.fix_list(db, user).sections)

