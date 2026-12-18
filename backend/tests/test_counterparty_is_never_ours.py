"""Our own company is never the counterparty. Ask Aegis read a Helix BioData NDA addressed to
"Aegis Pharma Ltd" (our entity), filed REQ-10408 with Aegis Pharma as the counterparty and added it
to the counterparty register. These guard the three places that happened: the chat filing, the
register, and the upload's metadata reader writing the contract's counterparty."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

import app.ai.controller as controller_module
import app.models  # noqa: F401
import app.parties.service as parties
from app.ai.controller import ai_controller
from app.ai.schemas import CitationInput, ContractMetadataOutput
from app.auth.models import User
from app.intake.chat_filing import filing_problem
from app.parties.models import LegalEntity


@pytest.fixture
def env(db_session, monkeypatch):
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    user = db_session.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if user is None:
        pytest.skip("needs a seeded user")
    tag = uuid.uuid4().hex[:6]
    db_session.add(LegalEntity(org_id=user.org_id, name=f"Zeta{tag} Pharma Ltd",
                               aliases=[f"Zeta{tag} Pharmaceuticals Private Limited"]))
    db_session.flush()
    return db_session, user, tag


def test_chat_filing_refuses_our_entity_as_counterparty(env):
    db, user, tag = env
    for name in (f"zeta{tag} pharma limited", f"Zeta{tag} Pharmaceuticals Pvt. Ltd."):
        msg = filing_problem(db, user, {"type_label": "Other", "counterparty": name})
        assert msg and "our own legal entity" in msg and f"Zeta{tag} Pharma Ltd" in msg
    assert "our own legal entity" not in (filing_problem(db, user, {"type_label": "Other",
                                                                    "counterparty": "Helix BioData"}) or "")


def test_register_refuses_our_entity_as_a_counterparty(env):
    db, user, tag = env
    payload = SimpleNamespace(name=f"Zeta{tag} Pharma Limited", jurisdiction="India", address=None,
                              contact_email="a@b.com")
    with pytest.raises(HTTPException) as e:
        parties.create(db, actor=user, kind="counterparty", payload=payload)
    assert e.value.status_code == 422


def test_metadata_never_writes_our_entity_as_the_counterparty(monkeypatch):
    monkeypatch.setattr(controller_module, "write_audit_log", lambda db, **kw: None)
    monkeypatch.setattr(controller_module, "write_timeline_event", lambda db, **kw: None)
    monkeypatch.setattr(parties, "our_entity_named", lambda db, org_id, name: name if "Aegis" in name else None)
    contract = SimpleNamespace(id="c-1", org_id="org-1", title="NDA", contract_type=None, counterparty_name=None,
                               jurisdiction=None, risk_level=None, value_amount=None, currency=None,
                               effective_date=None, expiration_date=None, metadata_json={},
                               updated_by_user_id=None)
    fake_db = SimpleNamespace(refresh=lambda *a, **k: None)
    for name, expected in (("Aegis Pharma Ltd", None), ("Helix BioData Inc", "Helix BioData Inc")):
        out = ContractMetadataOutput(confidence="high", citations=[CitationInput(quote="by and between")],
                                     counterparty_name=name)
        ai_controller._persist_metadata(fake_db, output=out, context=SimpleNamespace(contract=contract),
                                        created_by_user_id="u-1", request_id=None,
                                        skill_run=SimpleNamespace(id="run-1"))
        assert contract.counterparty_name == expected
