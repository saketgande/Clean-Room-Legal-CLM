from unittest.mock import MagicMock

from app.ai import prompt_versions, registry
from app.ai.agent_catalog import STANDALONE_AGENTS, all_agents
from app.ai.gateway import ai_gateway


def test_standalone_agents_have_default_prompts():
    for agent in STANDALONE_AGENTS:
        assert agent.prompt_key in prompt_versions.DEFAULT_SKILL_PROMPTS


def test_all_agents_lists_skills_and_standalone_with_no_dead_skill():
    ids = {a["id"] for a in all_agents()}
    assert {a.id for a in STANDALONE_AGENTS} <= ids
    assert "contract_brain_query_parse" not in ids
    assert "contract_brain_query_parse" not in {s.name for s in registry.skill_registry.all()}
    assert "contract_brain_query_parse" not in prompt_versions.DEFAULT_SKILL_PROMPTS


def test_agent_prompt_falls_back_to_default_when_no_db_override():
    db = MagicMock()
    db.scalar.return_value = None  # no active AIPromptVersion row for this org
    bundle = ai_gateway.prompt_for(db, "flow_router", org_id="org-1")
    assert bundle.skill_prompt == prompt_versions.DEFAULT_SKILL_PROMPTS["flow_router"]
    assert bundle.prompt_key == "flow_router"


def test_notice_agents_are_catalogued_and_the_old_extraction_agent_is_gone():
    from app.ai.gateway import feature_registry
    from app.ai.gateway.features import _AGENT_OUTPUT_MODELS

    ids = {a.id for a in STANDALONE_AGENTS}
    assert {"notice_reading_agent", "notice_order_deadline_agent", "notice_email_triage_agent",
            "notice_response_agent"} <= ids
    assert "notice_extraction_agent" not in ids | set(prompt_versions.DEFAULT_SKILL_PROMPTS)
    for key, model in _AGENT_OUTPUT_MODELS.items():
        assert feature_registry.get(key).output_model is model
