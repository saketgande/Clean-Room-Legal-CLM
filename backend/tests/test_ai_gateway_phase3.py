"""Phase 3 of the AI gateway: the standalone agents call Claude through it.

DB-free checks on the agents whose inputs don't need Postgres (email triage,
notice agents, notice reply). The intake agents (triage, form read, flow
router, litigation) use the identical call pattern and are verified live.
What each test pins: same prompt (+ guard), same budget, one ledger row, and
the agent's own fallback when the answer is missing, cut off or fails.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.ai.agent_catalog import UNTRUSTED_INPUT_GUARD
from app.ai.gateway.features import _AGENT_CALL_SHAPE
from app.ai.prompt_versions import DEFAULT_SKILL_PROMPTS
from app.core.config import settings
from tests.test_ai_gateway import (  # noqa: F401 — the autouse fixture applies here too
    FakeProvider,
    FakeSession,
    _ledger_uses_fake_sessions,
    _response,
)


@pytest.fixture(autouse=True)
def _real_ai_path(monkeypatch):
    monkeypatch.setattr(settings, "mock_claude", False)


def _budget(agent: str) -> int:
    """The reply budget is tuned in features.py (raised 2026-12-02 after cut-off answers); the test checks the
    gateway sends that table's value, not a copy of the number that goes stale."""
    return _AGENT_CALL_SHAPE[agent][1]


def _system(key: str) -> str:
    return DEFAULT_SKILL_PROMPTS[key] + "\n\n" + UNTRUSTED_INPUT_GUARD


# --- email triage ----------------------------------------------------------------
def test_email_classification_runs_through_the_gateway():
    from app.intake.email_triage_agent import _llm_classify

    db = FakeSession()
    provider = FakeProvider(_response(
        tool="classify_email", tool_input={"is_clm_related": True, "category": "NDA", "confidence": 0.9},
    ))
    out = _llm_classify(db, "org-1", "NDA please", "Need an NDA with Acme", claude_client=provider)

    assert out["is_clm_related"] is True and out["confidence"] == 0.9
    sent = provider.calls[0][1]
    assert sent["system_prompt"] == _system("email_triage_agent")
    assert (sent["tool_name"], sent["max_tokens"], sent["temperature"]) == ("classify_email", _budget("email_triage_agent"), 0.0)
    [row] = db.rows
    assert row.prompt_key == "email_triage_agent" and row.status == "succeeded"
    assert row.input_payload["user_prompt"].startswith("EMAIL SUBJECT:")  # same as the old logger stored


@pytest.mark.parametrize(
    "provider",
    [
        FakeProvider(error=TimeoutError()),
        FakeProvider(_response(text="no tool call")),
        FakeProvider(_response(tool="classify_email", tool_input={"is_clm_related": True}, stop="max_tokens")),
    ],
    ids=["failed", "no-answer", "cut-off"],
)
def test_email_classification_falls_back_and_is_recorded(provider):
    from app.intake.email_triage_agent import _llm_classify

    db = FakeSession()
    assert _llm_classify(db, "org-1", "s", "t", claude_client=provider) is None  # caller uses the heuristic
    assert len(db.rows) == 1 and db.rows[0].status in {"failed", "validation_failed"}


# --- notice agents (spec 018) -------------------------------------------------------
def _structured(agent, tool, tool_input, stop="tool_use"):
    from tests.test_ai_gateway import CTX

    db = FakeSession()
    provider = FakeProvider(_response(tool=tool, tool_input=tool_input, stop=stop))
    from app.ai.gateway.gateway import AIGateway

    out = AIGateway(provider=provider).structured_sync(
        db, agent, ctx=CTX, user_prompt="x", log_input={"chars": 1}
    )
    return db, provider, out


@pytest.mark.parametrize(
    ("agent", "tool", "budget", "payload", "model"),
    [
        ("notice_reading_agent", "read_legal_notice", _budget("notice_reading_agent"), {}, "NoticeReadingOutput"),
        ("notice_order_deadline_agent", "read_order_deadlines", _budget("notice_order_deadline_agent"), {"deadlines": []}, "OrderDeadlineOutput"),
        ("notice_email_triage_agent", "classify_notice_email", _budget("notice_email_triage_agent"), {"is_legal_notice": False}, "NoticeEmailVerdict"),
    ],
)
def test_notice_agents_run_through_the_gateway_with_a_validated_model(agent, tool, budget, payload, model):
    """The tool schema comes from the mapped model and the reply is validated against it."""
    db, provider, out = _structured(agent, tool, payload)
    sent = provider.calls[0][1]
    assert sent["system_prompt"] == _system(agent)
    assert (sent["tool_name"], sent["max_tokens"], sent["temperature"]) == (tool, budget, 0.0)
    assert type(out.data).__name__ == model
    assert out.prompt_version == "1.0.0" and db.rows[0].prompt_key == agent


def test_notice_email_verdict_missing_required_field_is_recorded_as_invalid():
    from app.ai.gateway import AIOutputInvalid

    with pytest.raises(AIOutputInvalid):
        _structured("notice_email_triage_agent", "classify_notice_email", {"confidence": "low"})


# --- notice reply (plain text) -----------------------------------------------------
NOTICE = SimpleNamespace(
    id="n-1", ref="NOT-1", subject="Breach", counterparty_name="Acme", case_number=None, court_name=None,
    notice_date=None, summary=None,
)


def test_notice_reply_runs_through_the_gateway():
    from app.notices.drafting import draft_notice_response

    db = FakeSession()
    provider = FakeProvider(_response(text="Dear Acme, ..."))
    out = draft_notice_response(db, org_id="org-1", notice=NOTICE, claude_client=provider)

    assert out == {"draft": "Dear Acme, ...", "generated": True}
    name, sent = provider.calls[0]
    assert name == "text" and sent["system_prompt"] == _system("notice_response_agent")
    assert (sent["max_tokens"], sent["temperature"]) == (_budget("notice_response_agent"), 0.2)
    [row] = db.rows
    assert (row.resource_type, row.resource_id, row.input_payload) == ("notice", "n-1", {"notice_id": "n-1"})


def test_notice_reply_empty_answer_uses_the_skeleton():
    from app.notices.drafting import draft_notice_response

    db = FakeSession()
    out = draft_notice_response(db, org_id="org-1", notice=NOTICE, claude_client=FakeProvider(_response(text="  ")))
    assert out["generated"] is False and out["draft"]
    assert db.rows[0].status == "validation_failed"
