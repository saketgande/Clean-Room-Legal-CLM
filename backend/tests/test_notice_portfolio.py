"""Portfolio (spec 018 A5.16). Failure modes guarded: a matrix that disagrees with the All-cases list it links
to, and the all-cases view open to someone without `notice:read`. Service level, rolled back."""

import pytest
from fastapi import HTTPException

from app.core.database import utcnow
from app.notices import boards, case_status, portfolio
from app.notices import schemas as s
from tests import test_notice_actions as _base

env = _base.env


def test_matrix_equals_the_cases_filter(env):
    """Each matrix cell is the count the All-cases list shows for the same department and risk."""
    env.notice(department="Finance", risk="high", subject="A")
    env.notice(department="Finance", risk="high", subject="B")
    env.notice(department="Finance", risk=None, subject="C")
    env.notice(department="Finance", risk="low", status="closed", closure_reason="closed",
               closed_at=utcnow(), subject="Closed")
    p = portfolio.build(env.db, env.admin)
    row = next(r for r in p.matrix if r["department"] == "Finance")
    for key, risk in (("high", "high"), ("none", "none"), ("low", "low")):
        listed = boards.cases(env.db, env.admin, s.CaseListParams(
            department="Finance", risk=risk, state="active")).counts.active
        assert row[key] == listed
    assert row["high"] >= 2 and row["none"] >= 1
    assert sum(r["high"] for r in p.matrix) == boards.cases(
        env.db, env.admin, s.CaseListParams(risk="high", state="active")).counts.active
    assert [t["quarter"] for t in p.trend][-1] == portfolio.quarter_label(case_status.local_today())
    assert len(p.trend) == 8 and sum(t["new"] for t in p.trend) >= 3


def test_without_read_the_portfolio_is_403(env):
    env.perms["value"] = {"notice:assigned"}
    with pytest.raises(HTTPException) as e:
        portfolio.build(env.db, env.admin)
    assert e.value.status_code == 403
