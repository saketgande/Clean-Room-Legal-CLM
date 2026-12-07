"""Executive views (spec 018 A5.20): portfolio, department view, quarterly report, department viewers."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel

from app.notices.case_status import PeriodLit
from app.notices.schemas import (
    ActionItem,
    CaseRow,
    CountRow,
    FixSection,
    NamedRef,
    ResultLit,
    _Out,
)


class DeptViewer(_Out):
    id: str
    user: NamedRef
    department: str


class DeptViewerCreate(BaseModel):
    user_id: str
    department: str


class Portfolio(_Out):
    period: PeriodLit
    matrix: list[dict]
    by_entity: list[CountRow]
    by_court: list[CountRow]
    high_risk: list[CaseRow]
    decisions: list[ActionItem]
    trend: list[dict]
    quality: list[FixSection]


class QuarterlyReport(_Out):
    quarter: str
    start: date
    end: date
    matrix: list[dict]
    by_court: list[CountRow]
    by_entity: list[CountRow]
    new: int
    decided: int
    rulings: dict[ResultLit, int]
    high_risk: list[CaseRow]
    decisions: list[dict]


class NoticeDepartmentView(_Out):
    cases: list[CaseRow]
    actions: list[ActionItem]
