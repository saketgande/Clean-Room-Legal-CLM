"""Ask Aegis filed REQ-10408 with answers it worked out itself (paper, a 3-year term against the document's 1,
Indian law against its Delaware, the party's jurisdiction) and took the liability cap as the deal value, and
reviewed the NDA against the Consultancy playbook because the picker preselected whatever came first."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.ai import tool_runtime
from app.intake.chat_filing import confirm_problem


def test_answers_the_user_has_not_confirmed_stop_the_filing_and_are_listed():
    args = {"answers": {"nda_term": "3 years", "governing_law": "India"}, "estimated_value": "USD 10,000",
            "counterparty_jurisdiction": "India"}
    msg = confirm_problem(args)
    assert all(s in msg for s in ("nda_term: 3 years", "governing_law: India", "USD 10,000", "liability cap"))
    assert confirm_problem({**args, "answers_confirmed": True}) is None
    assert confirm_problem({"answers": {}}) is None  # nothing worked out, nothing to confirm


class _Svc:
    def __init__(self, matching):
        self.matching = matching

    def playbook_for_contract(self, contract):
        return self.matching

    def get_playbook_for_user(self, *, playbook_id, user):
        raise HTTPException(404, "Playbook not found")


class _DB:
    def __init__(self, by_name=None):
        self.by_name = by_name

    def scalar(self, _stmt):
        return self.by_name


def test_auto_review_uses_the_contracts_own_playbook_and_a_name_is_accepted():
    nda = SimpleNamespace(id="pb-nda", name="Corporate NDA Negotiation Playbook v1.0")
    user, contract = SimpleNamespace(org_id="org-1"), SimpleNamespace()
    assert tool_runtime._playbook_by_ref(_DB(), _Svc(nda), ref="auto", contract=contract, user=user) is nda
    assert tool_runtime._playbook_by_ref(_DB(nda), _Svc(None), ref=nda.name, contract=contract, user=user) is nda
    with pytest.raises(HTTPException) as e:  # no matching playbook: ask, never fall back to the first one
        tool_runtime._playbook_by_ref(_DB(), _Svc(None), ref="auto", contract=contract, user=user)
    assert e.value.status_code == 422
