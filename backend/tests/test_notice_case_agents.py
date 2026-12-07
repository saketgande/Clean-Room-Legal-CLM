"""T070: the two court-case agents and the alias `kind` are wired end to end.

Guards against an agent added to the catalog but missing a prompt, call shape, output
model or mock payload (the gateway would then fail only at run time)."""
import pytest

from app.ai import prompt_versions
from app.ai.agent_catalog import STANDALONE_BY_ID, all_agents
from app.ai.gateway import feature_registry
from app.ai.gateway.features import _AGENT_CALL_SHAPE, _AGENT_OUTPUT_MODELS
from app.integrations._claude_mock import structured_payload_by_tool

AGENTS = {
    "case_identification_agent": "explain_case_identification",
    "case_category_agent": "pick_case_category",
    "entity_alias_agent": "suggest_entity_aliases",
}


@pytest.mark.parametrize("agent,tool", AGENTS.items())
def test_agent_is_fully_wired(agent, tool):
    assert agent in STANDALONE_BY_ID
    assert agent in {a["id"] for a in all_agents()}
    assert agent in prompt_versions.DEFAULT_SKILL_PROMPTS
    assert _AGENT_CALL_SHAPE[agent][0] == tool
    assert feature_registry.get(agent).output_model is _AGENT_OUTPUT_MODELS[agent]
    model = _AGENT_OUTPUT_MODELS[agent]
    model.model_validate(structured_payload_by_tool()[tool])


def test_alias_kind_defaults_and_rejects_unknown():
    from pydantic import ValidationError

    from app.ai.schemas import EntityAlias

    assert EntityAlias(name="X").kind == "spelling"
    assert EntityAlias(name="X", kind="former_name").kind == "former_name"
    with pytest.raises(ValidationError):
        EntityAlias(name="X", kind="nickname")


def test_category_prompt_mentions_acts_and_sections():
    assert "acts and sections" in prompt_versions.DEFAULT_SKILL_PROMPTS["case_category_agent"]
