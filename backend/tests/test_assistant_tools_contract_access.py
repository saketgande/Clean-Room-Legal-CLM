"""F5: the assistant's renewal, obligation and notice tools must hold the same
contract row gate (ethical walls + clearance) the pages hold. Chat is not a side
door around a wall."""

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.ai import tool_runtime as tr
from app.ai.tool_registry import (
    CompleteObligationInput,
    ListNoticesInput,
    ListRenewalsInput,
    NoticeRef,
)
from app.contracts.models import Contract
from app.core.enums import ObligationStatus
from app.notices.service import NoticesService
from app.obligations import service as obligations_service
from app.obligations.models import Obligation

USER = SimpleNamespace(id="u-1", org_id="org-1")


def _walled(self, *, contract_id, user, edit=False):
    raise HTTPException(404, "Contract not found")


class FakeDB:
    """Hands back one row by id and records every statement it is asked to run."""

    def __init__(self, obj=None):
        self.obj, self.statements, self.added = obj, [], []

    def get(self, model, key, **kwargs):
        if self.obj is not None and isinstance(self.obj, model) and key == self.obj.id:
            return self.obj
        if model is Contract:
            return SimpleNamespace(id=key, org_id="org-1", title="MSA", counterparty_name="Acme")
        return None

    def scalar(self, stmt):
        self.statements.append(stmt)
        return self.obj

    def scalars(self, stmt):
        self.statements.append(stmt)
        return SimpleNamespace(all=list)

    def refresh(self, obj, **kwargs):
        pass

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        pass

    def commit(self):
        pass


def _sql(stmt) -> str:
    return str(stmt.compile(compile_kwargs={"literal_binds": True}))


def _obligation(**kw):
    return Obligation(id="ob-1", org_id="org-1", contract_id="c-1", description="Send the report",
                      due_date=date(2026, 3, 10), status=ObligationStatus.OPEN, **kw)


# --- obligations -------------------------------------------------------------

def test_complete_obligation_tool_refuses_walled_contract(monkeypatch):
    """Chat closing a duty on a contract the user is walled from (only org was checked)."""
    from app.contracts.service import ContractService

    monkeypatch.setattr(ContractService, "get_contract_for_user", _walled)
    ob = _obligation()
    with pytest.raises(HTTPException) as exc:
        tr.tool_runtime._complete_obligation(
            FakeDB(ob), payload=CompleteObligationInput(obligation_id="ob-1"), user=USER)
    assert exc.value.status_code == 404
    assert ob.status == ObligationStatus.OPEN


def test_complete_obligation_tool_writes_audit_row(monkeypatch):
    """A chat completion left no obligation.completed compliance record (it skipped the service)."""
    from app.contracts.service import ContractService

    monkeypatch.setattr(ContractService, "get_contract_for_user", lambda self, **kw: None)
    audits = []
    monkeypatch.setattr(obligations_service, "write_audit_log", lambda db, **kw: audits.append(kw["action"]))
    ob = _obligation()
    out = tr.tool_runtime._complete_obligation(
        FakeDB(ob), payload=CompleteObligationInput(obligation_id="ob-1"), user=USER)
    assert audits == ["obligation.completed"]
    assert out["completed"] is True and ob.status == ObligationStatus.COMPLETED


def test_complete_obligation_tool_ignores_deleted_obligation(monkeypatch):
    """Chat completing a soft-deleted obligation the page can no longer see."""
    from app.contracts.service import ContractService

    monkeypatch.setattr(ContractService, "get_contract_for_user", lambda self, **kw: None)
    ob = _obligation(deleted_at=date(2026, 1, 1))
    with pytest.raises(HTTPException) as exc:
        tr.tool_runtime._complete_obligation(
            FakeDB(ob), payload=CompleteObligationInput(obligation_id="ob-1"), user=USER)
    assert exc.value.status_code == 404


# --- renewals ----------------------------------------------------------------

def test_list_renewals_tool_uses_contract_access_filter(monkeypatch):
    """The org-only renewal query coming back, listing walled contracts' renewals in chat."""
    monkeypatch.setattr(tr, "accessible_contract_filter", lambda user: Contract.id == "sentinel-gate")
    db = FakeDB()
    tr.tool_runtime._list_renewals(db, payload=ListRenewalsInput(), user=USER)
    assert "sentinel-gate" in _sql(db.statements[0])


# --- notices -----------------------------------------------------------------
# Visibility lives in NoticesService (404 for a notice the user may not see); the tools
# must pass the user through, never bypass the service.

def _brief_row():
    return SimpleNamespace(
        id="n-1", ref="NTC-1", subject="Breach notice", status="open", owner=SimpleNamespace(name="Asha"),
        next_deadline=SimpleNamespace(due_date=date(2026, 12, 1), source_label="Stated in the notice",
                                      days_to_due=1, needs_confirmation=False),
        court=SimpleNamespace(status="Pending"))


def test_read_notice_not_visible_is_404(monkeypatch):
    """Chat is not a side door: an invisible notice stays a 404 through the tool."""
    def _hidden(self, user, notice_id):
        raise HTTPException(404, "Notice not found")

    monkeypatch.setattr(NoticesService, "get_detail", _hidden)
    with pytest.raises(HTTPException) as exc:
        tr.tool_runtime._read_notice(FakeDB(), payload=NoticeRef(notice_id="n-1"), user=USER)
    assert exc.value.status_code == 404


def test_list_notices_goes_through_the_service_with_the_user(monkeypatch):
    seen = {}

    def _list(self, user, params):
        seen["user"], seen["params"] = user, params
        return SimpleNamespace(items=[_brief_row()], total=1)

    monkeypatch.setattr(NoticesService, "list_notices", _list)
    monkeypatch.setattr(tr, "_case_facts", lambda db, ids: {})  # the case facts are tested against a real DB
    out = tr.tool_runtime._list_notices(FakeDB(), payload=ListNoticesInput(overdue_only=True), user=USER)
    assert seen["user"] is USER and seen["params"].deadline_to is not None
    row = out["notices"][0]
    assert (out["total"], row["ref"], row["owner"], row["court_status"]) == (1, "NTC-1", "Asha", "Pending")
    assert row["next_deadline"]["source"] == "Stated in the notice"


def test_list_notices_unknown_status_is_a_plain_answer():
    out = tr.tool_runtime._list_notices(FakeDB(), payload=ListNoticesInput(status="bogus"), user=USER)
    assert out["total"] == 0 and "bogus" in out["note"]


def test_notice_tools_use_the_notice_permission_and_create_is_gone():
    from app.ai.tool_registry import tool_registry

    for name in ("list_notices", "read_notice", "draft_notice_response"):
        assert tool_registry.get(name).required_permission == "notice:assigned"
    assert "create_notice" not in {s.name for s in tool_registry.all()}
