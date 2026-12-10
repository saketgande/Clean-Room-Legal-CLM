"""Mock Claude responses, isolated from the production HTTP client.

Pulled out of `claude.py` so the production code surface is uncluttered and
the keyword-matching test fixtures can be unit-tested independently.
"""

from __future__ import annotations

import re
from typing import Any


def _empty_notice_reading() -> dict[str, Any]:
    """Every suggestion null at low confidence; no deadline stated."""
    from app.ai.schemas import NoticeReadingOutput

    out = NoticeReadingOutput().model_dump(mode="json")
    out["deadline"]["facts"] = {"stated": False}
    return out


def _mock_department(user_prompt: str) -> str | None:
    """The first option of the prompt's "Departments:" line, so mock mode exercises the department path."""
    m = re.search(r"^Departments: *([^;\n]+)", user_prompt, re.MULTILINE)
    return m.group(1).strip() if m else None


def structured_payload_by_tool(user_prompt: str = "") -> dict[str, dict[str, Any]]:
    """Canned tool_use payloads returned when ``settings.mock_claude`` is on.

    Add new tools here when new structured skills are introduced.
    """
    return {
        "read_legal_notice": _empty_notice_reading(),
        "read_order_deadlines": {"deadlines": [], "confidence": "low"},
        "suggest_entity_aliases": {"aliases": [
            {"name": "Mock Short Name", "note": "Short form", "kind": "short_form"},
            {"name": "Mock Co", "note": None, "kind": "spelling"},
        ]},
        "explain_case_identification": {
            "leaning": "unsure", "explanation": "Mock mode: no explanation.",
        },
        "pick_case_category": {"category_key": None, "reason": "Mock mode",
                               "department": _mock_department(user_prompt)},
        "classify_notice_email": {
            "is_legal_notice": False, "confidence": "low", "reason": "Mock mode",
        },
        "return_contract_metadata_extraction": {
            "title": None,
            "contract_type": None,
            "counterparty_name": None,
            "jurisdiction": None,
            "risk_level": None,
            "value_amount": None,
            "currency": None,
            "effective_date": None,
            "expiration_date": None,
            "confidence": "low",
            "citations": [],
            "notes": "Mock Claude mode returned no extracted metadata.",
        },
        "return_clause_extraction": {
            "clauses": [],
            "extraction_notes": "Mock Claude mode returned no clauses.",
        },
        "return_clause_labeling": {
            "labels": [],
            "extraction_notes": "Mock Claude mode returned no clause labels.",
        },
        "return_obligation_extraction": {
            "obligations": [],
            "extraction_notes": "Mock Claude mode returned no obligations.",
        },
        "return_renewal_extraction": {
            "term_kind": "unclear",
            "notice_terms": [],
            "confidence": "low",
            "needs_review": True,
            "citations": [],
        },
        "return_tabular_cell_extraction": {
            "answer": "",
            "not_found": True,
            "confidence": "low",
            "citations": [],
        },
        "return_tabular_row_extraction": {"answers": []},
        "return_tabular_review_chat": {
            "answer": "Mock Claude mode is enabled, so no live tabular-review answer was generated.",
            "citations": [],
        },
        "return_contract_brain_answer": {
            "answer": "Mock Claude mode is enabled, so no live Contract Brain answer was generated.",
            "citations": [],
            "confidence": "low",
            "limitations": "Mock mode: no model reasoning performed.",
        },
        # Not a list question, so mock-mode /ask keeps going to search as it always did.
        "return_portfolio_filter": {"is_list_question": False},
        "return_assistant_streaming": {
            "answer": "Mock Claude mode is enabled, so no live legal answer was generated.",
            "citations": [],
            "tool_results": [],
        },
        "return_contract_docx_generation": {
            "title": "Generated Contract",
            "sections": [{"heading": "Overview", "body": "Draft content placeholder generated in mock Claude mode."}],
            "assumptions": ["Mock Claude mode is enabled."],
            "citations": [],
        },
        "return_contract_edit_suggestions": {"edits": [], "summary": "Mock Claude mode returned no edits."},
        "return_playbook_review": {
            "deviations": [],
            "summary": "Mock Claude mode returned no playbook deviations.",
            "citations": [],
        },
        "suggest_nice_class": {
            "nice_class": "35",
            "reasoning": "Mock Claude mode default — class 35 (advertising and business "
            "management) covers most general business marks when no live classification "
            "was performed.",
        },
        # Agents whose answer is validated by an output model (app/ai/output_format): an empty {} is no longer a
        # valid answer, so each needs a minimal valid one. Placeholders only; none claims a real reading.
        "triage_request": {
            "category": "General", "complexity": "simple", "risk": "low", "urgency": "Medium",
            "confidence": 0.5, "reasoning": "Mock Claude mode returned a placeholder triage.", "needs_human": True,
        },
        "suggest_flow": {
            "flow_id": None, "confidence": 0.0, "alternatives": [], "needs_human": True,
            "reasoning": "Mock Claude mode did not pick a workflow.",
        },
        "assess_litigation": {
            "matter_type": "Litigation / dispute", "legal_hold_required": True, "outside_counsel_likely": True,
            "settlement_posture": "unknown", "summary": "Mock Claude mode returned a placeholder assessment.",
            "assessment_confidence": 0.3, "flow_id": None, "flow_confidence": 0.0,
            "flow_reasoning": "Mock Claude mode did not pick a workflow.",
        },
        "extract_notice_fields": {"confidence": 0.0},
        "read_request": {"summary": "", "mismatches": [], "bespoke_asks": [], "negotiation_points": []},
        "recommend_renewal": {
            "decision": "renew", "rationale": "Mock Claude mode returned a placeholder recommendation.",
            "confidence": "low",
        },
        "draft_playbook_rules": {"rules": []},
        "extract_journal_entries": {"entries": []},
        "clause_parents": {"answers": []},
        "classify_email": {"is_clm_related": False, "category": None, "confidence": 0.0},
    }


def select_mock_tool(
    *,
    user_text: str,
    tool_names: set[str],
) -> tuple[str | None, dict[str, Any]]:
    """Pick which of the available tools to "call" for a user message.

    The selection is intentionally simple keyword matching; the goal is to
    exercise the streaming/tool-use code paths in mock mode, not to perform
    real reasoning. Returning (None, {}) means "respond with plain text".
    """
    text = user_text.lower()
    # --- Spec A portfolio tools (deterministic demo behavior in mock mode) ---
    if ("attention" in text or "this week" in text or "need" in text) and "my_attention_items" in tool_names:
        return "my_attention_items", {"window_days": 7}
    if "obligation" in text and "list_obligations" in tool_names and ("due" in text or "next" in text or "day" in text):
        import re as _re
        _m = _re.search(r"(\d+)\s*day", text)
        return "list_obligations", {
            "due_within_days": int(_m.group(1)) if _m else 30,
            "group_by": "counterparty" if ("client" in text or "counterpart" in text) else None,
        }
    if "find_contracts" in tool_names and ("summar" in text or "liabilit" in text or "cap" in text) and (
        "msa" in text or "nda" in text or "agreement" in text or '"' in text
    ):
        return "find_contracts", {"query": _mock_query(text)}
    if "find" in text and "find_in_contract" in tool_names:
        return "find_in_contract", {
            "contract_handle": "contract-0",
            "query": _mock_query(text),
        }
    if "playbook" in text and "redline" in text and "redline_against_playbook" in tool_names:
        return "redline_against_playbook", {
            "contract_handle": "contract-0",
            "playbook_id": "mock-playbook-id",
        }
    if "playbook" in text and "run_playbook_review" in tool_names:
        return "run_playbook_review", {
            "contract_handle": "contract-0",
            "playbook_id": "mock-playbook-id",
        }
    if ("edit" in text or "redline" in text) and "edit_contract" in tool_names:
        return "edit_contract", {
            "contract_handle": "contract-0",
            "instructions": "Apply the requested contract edit.",
        }
    if ("generate" in text or "draft" in text) and "generate_contract_docx" in tool_names:
        return "generate_contract_docx", {
            "title": "Generated Contract",
            "instructions": "Generate a contract draft from the user request.",
        }
    if "replicate" in text and "replicate_contract_version" in tool_names:
        return "replicate_contract_version", {"contract_handle": "contract-0"}
    if "status" in text and "get_contract_status" in tool_names:
        return "get_contract_status", {"contract_handle": "contract-0"}
    if ("workflow" in text or "workflows" in text) and "list_workflows" in tool_names:
        return "list_workflows", {}
    if (
        ("contract" in text or "summar" in text or "read" in text)
        and "read_contract" in tool_names
    ):
        return "read_contract", {"contract_handle": "contract-0"}
    return None, {}


def _mock_query(user_text: str) -> str:
    quoted = user_text.split('"')
    if len(quoted) >= 3 and quoted[1].strip():
        return quoted[1].strip()
    words = [word.strip(".,?!:;") for word in user_text.split()]
    ignored = {"find", "in", "the", "contract", "for", "show", "me", "search"}
    for word in reversed(words):
        if word and word not in ignored:
            return word
    return "agreement"
