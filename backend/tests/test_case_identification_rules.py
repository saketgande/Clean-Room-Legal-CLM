"""Case identification rules (spec 018 A3.4, D2).

Failure modes guarded: a similar name auto-confirmed, a threshold edge (0.85 / 0.50 inclusive) flipping
a band, an auto decision teaching the scorer (only person labels count), a category key the org does not
have being saved, and a failed AI call raising into the job instead of leaving the case for a person.
Rolled back at the end; the AI is the mock.
"""

import asyncio
import uuid
from datetime import date

import pytest
from sqlalchemy import select

import app.models  # noqa: F401
from app.auth.models import User
from app.core.database import SessionLocal, utcnow
from app.notices.court import identify as i
from app.notices.court.models import CourtCaseCandidate as Cand
from app.notices.models import NoticeCategory

T = i.Thresholds(0.85, 0.50)
EMPTY = i.EntityHistory({}, 0, frozenset(), {})
ACME = "Acme Industries Private Limited"


def sc(parties, *, aliases=(), matched=(), history=EMPTY, case_type=None, **kw):
    return i.score(legal_name=ACME, aliases=list(aliases), matched_aliases=list(matched), parties=parties,
                   case_type=case_type, case_number=kw.get("case_number", "CC 1/2024"),
                   filing_date=kw.get("filing_date", date(2024, 1, 1)),
                   next_hearing_date=kw.get("next_hearing_date", date(2025, 1, 1)),
                   decided=kw.get("decided", False), history=history, thresholds=T)


def p(name, role="respondent"):
    return {"name": name, "role": role}


def test_legal_name_is_identified():
    r = sc([p("M/s ACME Industries Pvt. Ltd."), p("Ravi Kumar", "petitioner")])
    assert (r.score, r.identification, r.our_role) == (0.90, "identified", "respondent")
    assert r.evidence[0]["signal"] == "legal_name" and r.uncertainties == [] and r.missing == []


def test_exact_alias_and_several_names():
    r = sc([p("Acme Industries")], aliases=["Acme Industries"], matched=["Acme Industries", ACME])
    assert r.score == 0.90 and [e["signal"] for e in r.evidence] == ["exact_name", "several_names"]


def test_extra_words_goes_to_review_with_uncertainty():
    r = sc([p("Acme Industries Private Limited Trading Division")], aliases=["Acme Industries"])
    assert (r.score, r.identification) == (0.65, "needs_review")
    assert "Trading Division".lower() in r.uncertainties[0].lower()


def test_similar_and_no_match_are_unlikely():
    assert sc([p("Acme Traders")]).score == 0.30
    r = sc([p("Someone Else")])
    assert (r.score, r.identification, r.matched_party) == (0.10, "unlikely", None)


def test_short_alias_penalised():
    r = sc([p("Acme")], aliases=["Acme"])
    assert r.score == 0.70 and "short name" in r.uncertainties[0]


def test_boundaries_inclusive_and_clamp():
    assert i.band(0.85, T) == "identified" and i.band(0.8499, T) == "needs_review"
    assert i.band(0.50, T) == "needs_review" and i.band(0.49, T) == "unlikely"
    h = i.EntityHistory({"cheque": 5}, 5, frozenset({i.core(ACME)}), {})
    assert sc([p(ACME)], matched=[ACME, "Acme Industries"], history=h, case_type="Cheque").score == 1.0


def test_person_history_only():
    rej = i.EntityHistory({}, 0, frozenset(), {i.core("Acme Traders"): date(2025, 3, 1)})
    r = sc([p("Acme Traders")], history=rej)
    assert r.score == 0.0 and "2025-03-01" in r.uncertainties[-1]
    conf = i.EntityHistory({}, 0, frozenset({i.core("Acme Traders")}), {})
    assert sc([p("Acme Traders")], history=conf).score == 0.40


def test_missing_lines():
    r = sc([{"name": ACME}], filing_date=None, next_hearing_date=None, case_number=None)
    assert len(r.missing) == 4
    assert len(sc([{"name": ACME}], filing_date=None, next_hearing_date=None, case_number="x",
                  decided=True).missing) == 2


def test_title_and_decided():
    assert i.case_title([p("A", "petitioner"), p("B", "petitioner"), p("C")]) == "A and others v. C"
    assert i.case_title([]) == "Untitled case"
    assert i.is_decided("Disposed", None) and i.is_decided(None, date(2021, 1, 1))
    assert not i.is_decided("Pending", None)


@pytest.fixture
def env(monkeypatch):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    user = db.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if user is None:
        pytest.skip("needs a seeded user")
    yield db, user
    db.rollback()
    db.close()


def _cand(db, org_id, **kw):
    c = Cand(org_id=org_id, purpose="discovery", provider_case_id=uuid.uuid4().hex[:16].upper(),
             parties=[p(ACME), p("Ravi", "petitioner")], matched_party=ACME, **kw)
    db.add(c)
    db.flush()
    return c


def test_thresholds_default_and_save(env):
    db, _ = env
    org = f"org-{uuid.uuid4().hex[:6]}"
    assert i.get_thresholds(db, org) == T
    i.save_thresholds(db, org, i.Thresholds(0.9, 0.4))
    db.flush()
    assert i.get_thresholds(db, org) == i.Thresholds(0.9, 0.4)
    with pytest.raises(ValueError):
        i.save_thresholds(db, org, i.Thresholds(0.3, 0.6))


def test_validation_counts_person_labels_only(env):
    db, user = env
    org = user.org_id
    before = i.validation(db, org, T)
    _cand(db, org, score=0.9, status="rejected", decided_by="person", decided_at=utcnow())
    _cand(db, org, score=0.3, status="confirmed", decided_by="person", decided_at=utcnow())
    _cand(db, org, score=0.95, status="confirmed", decided_by="auto", decided_at=utcnow())
    v = i.validation(db, org, T)
    assert v["labelled"] == before["labelled"] + 2
    assert v["wrong_auto"] == before["wrong_auto"] + 1 and v["missed"] == before["missed"] + 1
    assert v["note"] and [b["band"] for b in v["bands"]] == ["identified", "needs_review", "unlikely"]


def test_history_ignores_auto_for_party_signals(env):
    db, user = env
    from app.parties.models import LegalEntity
    e = LegalEntity(org_id=user.org_id, name=ACME, aliases=[], active=True, source="aegis",
                    external_ref=uuid.uuid4().hex[:6])
    db.add(e)
    db.flush()
    _cand(db, user.org_id, legal_entity_id=e.id, status="confirmed", decided_by="auto", case_type="X")
    _cand(db, user.org_id, legal_entity_id=e.id, status="confirmed", decided_by="person", case_type="X")
    h = i.entity_history(db, user.org_id, e.id)
    assert h.confirmed_total == 2 and h.confirmed_types == {"x": 2}
    assert h.person_confirmed_parties == frozenset({i.core(ACME)})


def test_pick_category_sync_unknown_key_and_failure(env, monkeypatch):
    db, user = env
    org = user.org_id
    cat = db.scalar(select(NoticeCategory).where(NoticeCategory.org_id == org, NoticeCategory.active.is_(True)))
    if cat is None:
        cat = NoticeCategory(org_id=org, key=f"k{uuid.uuid4().hex[:6]}", name=f"n{uuid.uuid4().hex[:6]}")
        db.add(cat)
        db.flush()
    cand = _cand(db, org, our_role="respondent")

    class R:
        call_id = "c1"

        def __init__(self, key):
            self.data = type("D", (), {"category_key": key, "reason": "because"})()

    class G:
        def __init__(self, key):
            self.key = key

        def structured_sync(self, *a, **k):
            self.prompt = k["user_prompt"]
            return R(self.key)

    g = G(cat.key)
    monkeypatch.setattr(i, "gateway_for", lambda *a: g)
    assert i.pick_category_sync(db, cand, user_id=None, acts=["NI Act s.138"]) == (cat.id, "because", "c1", None)
    assert "NI Act s.138" in g.prompt
    monkeypatch.setattr(i, "gateway_for", lambda *a: G("not-a-category"))
    assert i.pick_category_sync(db, cand, user_id=None)[0] is None

    class Boom:
        def structured_sync(self, *a, **k):
            raise RuntimeError("provider down")

    monkeypatch.setattr(i, "gateway_for", lambda *a: Boom())
    cid, reason, call, _dept = i.pick_category_sync(db, cand, user_id=None)
    assert cid is None and reason and call is None


def test_explain_stores_mock_leaning(env):
    db, user = env
    cand = _cand(db, user.org_id, score=0.6, identification="needs_review", evidence=[], uncertainties=[])
    asyncio.run(i.explain(db, cand, job_id="job-1"))
    assert cand.ai_leaning == "unsure" and cand.ai_explanation and cand.ai_call_id
