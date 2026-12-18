"""A workflow run already locked by another request must be refused at once, not waited on.

The run routes are `async def` and lock the row with a sync session, so waiting blocks the
event loop, while the holder needs that loop to finish its await and commit. That froze the
whole backend until the idle-transaction timeout (2026-12-14)."""

import time

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

import app.models  # noqa: F401  registers every domain's models for mapper config
from app.auth.models import User
from app.contracts.models import Contract
from app.core.database import SessionLocal
from app.intake.models import IntakeRequest
from app.organizations.models import Organization
from app.workflows.models import WorkflowRun, WorkflowStepRun
from app.workflows.routes import _lock_run
from tests.test_contract_workflow_assignee_access import (
    _contract,
    _org,
    _run_with_human_task,
    _user,
)


@pytest.fixture
def run_id():
    """A committed run (an uncommitted one is invisible to the second session, so nothing to lock)."""
    s = SessionLocal()
    org = _org(s)
    user = _user(s, org.id, "owner")
    run = _run_with_human_task(s, org_id=org.id, requester_id=user.id,
                               contract_id=_contract(s, org_id=org.id, owner_id=user.id).id,
                               assignee_user_id=None)
    s.commit()
    ids = (org.id, user.id, run.id, run.request_id)
    s.close()
    yield run.id
    s = SessionLocal()
    org_id, user_id, rid, req_id = ids
    s.execute(delete(WorkflowStepRun).where(WorkflowStepRun.flow_run_id == rid))
    s.execute(delete(WorkflowRun).where(WorkflowRun.id == rid))
    s.execute(delete(IntakeRequest).where(IntakeRequest.id == req_id))
    s.execute(delete(Contract).where(Contract.org_id == org_id))
    s.execute(delete(User).where(User.id == user_id))
    s.execute(delete(Organization).where(Organization.id == org_id))
    s.commit()
    s.close()


def test_a_run_locked_by_another_request_is_refused_with_409_without_waiting(run_id):
    holder, second = SessionLocal(), SessionLocal()
    try:
        holder.execute(select(WorkflowRun).where(WorkflowRun.id == run_id).with_for_update())
        started = time.monotonic()
        with pytest.raises(HTTPException) as err:
            _lock_run(second, run_id)
        assert err.value.status_code == 409
        assert time.monotonic() - started < 2
        # The refused session was rolled back and is usable for the rest of the request.
        assert second.scalar(select(WorkflowRun.id).where(WorkflowRun.id == run_id)) == run_id
    finally:
        holder.rollback()
        holder.close()
        second.close()


def test_a_free_run_is_locked_and_returned(run_id):
    s: Session = SessionLocal()
    try:
        assert _lock_run(s, run_id).id == run_id
        assert _lock_run(s, "no-such-run") is None
    finally:
        s.rollback()
        s.close()
