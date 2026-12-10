"""Quarterly report (spec 018 A5.19): the same numbers as JSON and as an Excel workbook, one sheet per section.
Open-at-quarter-end = filed by then and not decided by then. No commit here; the route writes the audit row."""

from __future__ import annotations

import io
import re
from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.notices import access, boards, case_status, portfolio
from app.notices.court.models import CourtCase
from app.notices.exec_schemas import QuarterlyReport
from app.notices.models import Notice, NoticeEvent, NoticeHearing


def quarter_range(quarter: str) -> tuple[date, date]:
    m = re.fullmatch(r"(\d{4})-Q([1-4])", quarter or "")
    if not m:
        raise HTTPException(422, "quarter must look like 2026-Q4.")
    y, q = int(m[1]), int(m[2])
    start = date(y, 3 * q - 2, 1)
    nxt = date(y + (q == 4), 1 if q == 4 else 3 * q + 1, 1)
    return start, nxt - timedelta(days=1)


def build(db: Session, user: User, quarter: str) -> QuarterlyReport:
    access.require_queue_access(db, user)
    start, end = quarter_range(quarter)
    vis = access.visible_filter(db, user)
    filed, decided = case_status.filed_on_expr(), case_status.decided_on_expr()
    open_at_end = [filed <= end, or_(decided.is_(None), decided > end)]

    def count(*conds) -> int:
        return db.scalar(select(func.count()).select_from(Notice)
                         .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id).where(vis, *conds)) or 0

    rulings = dict.fromkeys(portfolio.RESULTS, 0)
    for result, n in db.execute(
            select(NoticeHearing.result, func.count()).join(Notice, Notice.id == NoticeHearing.notice_id)
            .where(vis, NoticeHearing.result.is_not(None), NoticeHearing.hearing_date.between(start, end))
            .group_by(NoticeHearing.result)):
        if result in rulings:
            rulings[result] = n
    after = datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1)
    before = datetime(start.year, start.month, start.day, tzinfo=UTC)
    people = {}
    taken = []
    for ev, n, case in db.execute(
            select(NoticeEvent, Notice, CourtCase).join(Notice, Notice.id == NoticeEvent.notice_id)
            .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id)
            .where(vis, NoticeEvent.kind == "decision_recorded", NoticeEvent.created_at >= before,
                   NoticeEvent.created_at < after).order_by(NoticeEvent.created_at)):
        d = ev.data or {}
        if ev.actor_user_id and ev.actor_user_id not in people:
            u = db.get(User, ev.actor_user_id)
            people[ev.actor_user_id] = u.full_name if u else None
        taken.append({"notice_id": n.id, "title": boards.case_title(n, case), "step": d.get("step_name"),
                      "choice": d.get("choice"), "by": people.get(ev.actor_user_id),
                      "at": ev.created_at.isoformat()})
    return QuarterlyReport(
        quarter=quarter, start=start, end=end, matrix=portfolio.matrix(db, vis, *open_at_end),
        by_court=portfolio.by_court(db, vis, *open_at_end), by_entity=portfolio.by_entity(db, vis, *open_at_end),
        new=count(and_(filed >= start, filed <= end)), decided=count(and_(decided >= start, decided <= end)),
        rulings=rulings, high_risk=portfolio.high_risk(db, user), decisions=taken)


def to_xlsx(r: QuarterlyReport) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append(["Quarter", r.quarter])
    ws.append(["From", r.start.isoformat()])
    ws.append(["To", r.end.isoformat()])
    ws.append(["New", r.new])
    ws.append(["Decided", r.decided])

    def sheet(name: str, head: list[str], rows: list[list]):
        w = wb.create_sheet(name)
        w.append(head)
        for row in rows:
            w.append(row)

    sheet("Open by risk", ["Department", "High", "Medium", "Low", "Not set"],
          [[m["department"] or "Not set", m["high"], m["medium"], m["low"], m["none"]] for m in r.matrix])
    sheet("By court", ["Court", "Cases"], [[c.label, c.count] for c in r.by_court])
    sheet("By entity", ["Entity", "Cases"], [[c.label, c.count] for c in r.by_entity])
    sheet("Rulings", ["Result", "Count"], [[k, v] for k, v in r.rulings.items()])
    sheet("High risk", ["Title", "Department", "Status", "Next hearing", "Last outcome", "Owner"],
          [[c.title, c.department, c.court_status, c.next_hearing_date.isoformat() if c.next_hearing_date else None,
            c.last_outcome, c.owner.name if c.owner else None] for c in r.high_risk])
    sheet("Decisions", ["Case", "Step", "Choice", "By", "At"],
          [[d["title"], d["step"], d["choice"], d["by"], d["at"]] for d in r.decisions])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
