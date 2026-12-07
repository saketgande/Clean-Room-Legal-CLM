"""Quarterly report (spec 018 A5.19). Failure modes guarded: the workbook and the JSON telling different
numbers, an export that leaves no audit row, and a malformed quarter."""

import asyncio
import io

import pytest
from fastapi import HTTPException

from app.core.audit import AuditLog
from app.notices import case_status, exec_routes, portfolio, reports
from tests import test_notice_actions as _base

env = _base.env


def _quarter():
    return portfolio.quarter_label(case_status.local_today())


def _body(resp) -> bytes:
    async def read():
        return b"".join([c async for c in resp.body_iterator])
    return asyncio.run(read())


def test_json_and_xlsx_carry_the_same_numbers_and_export_is_audited(env):
    from openpyxl import load_workbook

    env.notice(department="Finance", risk="high", received_on=case_status.local_today())
    q = _quarter()
    report = exec_routes.quarterly_report(quarter=q, format="json", user=env.admin, _screen=None, db=env.db)
    resp = exec_routes.quarterly_report(quarter=q, format="xlsx", user=env.admin, _screen=None, db=env.db)
    wb = load_workbook(io.BytesIO(_body(resp)))
    summary = {r[0]: r[1] for r in wb["Summary"].iter_rows(values_only=True)}
    assert summary["New"] == report.new >= 1 and summary["Decided"] == report.decided
    cells = [r for r in wb["Open by risk"].iter_rows(min_row=2, values_only=True)]
    assert sum(r[1] for r in cells) == sum(m["high"] for m in report.matrix)
    assert 'notices-' + q in resp.headers["content-disposition"]
    audits = env.db.query(AuditLog).filter_by(action="notice.report_exported").all()
    assert {(a.after or {}).get("format") for a in audits} >= {"json", "xlsx"}


def test_bad_quarter_is_422(env):
    with pytest.raises(HTTPException) as e:
        reports.build(env.db, env.admin, "2026-Q5")
    assert e.value.status_code == 422
