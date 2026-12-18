"""A request on the other side's paper is about THEIR document. REQ-10408 was filed from Ask Aegis without
the Helix NDA the user had just uploaded in the chat, so its workflow's AI review had nothing to read, and
"Draft" then put our own NDA template on it. These guard the chat filing and the template rule."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

import app.models  # noqa: F401
from app.auth.models import User
from app.intake.chat_filing import filing_problem
from app.intake.drafting import THEIR_PAPER_NOTE, template_skip


def test_their_paper_never_gets_our_template_until_their_document_is_the_contract():
    req = SimpleNamespace(field_values={"paper": "Their paper"}, contract_id=None, type_label="New agreement · NDA",
                          description="")
    assert template_skip(req) == ("their_paper", "No draft: their paper", THEIR_PAPER_NOTE)
    assert template_skip(SimpleNamespace(**{**vars(req), "contract_id": "c-1"})) is None
    assert template_skip(SimpleNamespace(**{**vars(req), "field_values": {"paper": "Our template"}})) is None


@pytest.fixture
def user(db_session):
    u = db_session.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if u is None:
        pytest.skip("needs a seeded user")
    return db_session, u


def test_chat_filing_on_their_paper_needs_their_document(user):
    db, u = user
    args = {"type_label": "New agreement · NDA", "counterparty": "Helix BioData", "answers": {"paper": "Their paper"}}
    assert "contract_id" in filing_problem(db, u, args)
    with pytest.raises(HTTPException) as e:  # a contract the user cannot open is never linked
        filing_problem(db, u, {**args, "contract_id": "no-such-contract"})
    assert e.value.status_code == 404
