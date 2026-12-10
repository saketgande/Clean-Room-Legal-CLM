"""Dev reset of court-search data (spec 018 A3.13, D7, T084).

Failure modes guarded: a dry run that deletes, an apply that takes a paper notice or a case a kept
notice still points at (or the legal-hold notice), rows left behind that break the FK order, the
audit log or spend ledger being lost, a second run that keeps "deleting", and the tool running in
production. Test database only; commit -> flush and rolled back at the end."""

import uuid
from datetime import date

import pytest
from sqlalchemy import func, select

import app.models  # noqa: F401
from app.auth.models import User
from app.contract_files.models import StorageObject
from app.core.config import settings
from app.core.database import SessionLocal, utcnow
from app.core.models import AuditLog
from app.notices.court import reset_dev
from app.notices.court.models import (
    CourtCase,
    CourtCaseCandidate,
    CourtCaseOrder,
    CourtSyncRun,
)
from app.notices.models import Notice, NoticeDeadline, NoticeDocument, NoticeEvent


@pytest.fixture
def env(monkeypatch):
    db = SessionLocal()
    monkeypatch.setattr(db, "commit", db.flush)
    admin = db.scalar(select(User).where(User.org_id.is_not(None)).order_by(User.created_at))
    if admin is None:
        pytest.skip("needs a seeded user")
    org = admin.org_id

    def case() -> CourtCase:
        c = CourtCase(org_id=org, provider_case_id=uuid.uuid4().hex[:16].upper(), is_official_cnr=True)
        db.add(c)
        db.flush()
        return c

    def notice(source: str, c: CourtCase | None, hold: bool = False) -> Notice:
        n = Notice(org_id=org, direction="received", source=source, review_state="passed",
                   court_case_id=c.id if c else None, legal_hold=hold)
        db.add(n)
        db.flush()
        return n

    class E:
        pass

    e = E()
    e.__dict__.update(db=db, org=org, case=case, notice=notice)
    yield e
    db.rollback()
    db.close()


def _exists(db, model, ident) -> bool:
    return db.get(model, ident) is not None


def _seed(env):
    db = env.db
    gone_case, orphan, kept_case, held_case = env.case(), env.case(), env.case(), env.case()
    found = env.notice("discovery", gone_case)
    paper = env.notice("upload", kept_case)
    held = env.notice("discovery", held_case, hold=True)
    so = StorageObject(org_id=env.org, storage_key=f"t/{uuid.uuid4().hex}", filename="n.pdf",
                       mime_type="application/pdf", size_bytes=1, sha256_hash="0" * 64)
    db.add(so)
    db.flush()
    doc = NoticeDocument(org_id=env.org, notice_id=found.id, storage_object_id=so.id, filename="n.pdf",
                         mime_type="application/pdf", size_bytes=1, sha256="0" * 64, role="original")
    dl = NoticeDeadline(org_id=env.org, notice_id=found.id, kind="hearing", due_date=date(2030, 1, 1),
                        source_kind="court_record", source_label="court")
    ev = NoticeEvent(org_id=env.org, notice_id=found.id, kind="created", body="x")
    cand = CourtCaseCandidate(org_id=env.org, purpose="discovery", provider_case_id=uuid.uuid4().hex[:16])
    order = CourtCaseOrder(org_id=env.org, court_case_id=gone_case.id, provider_order_ref="o1", kind="interim")
    run = CourtSyncRun(org_id=env.org, court_case_id=orphan.id, trigger="manual", status="queued",
                       queued_at=utcnow(), fields_changed=[], cost_inr=0)
    db.add_all([doc, dl, ev, cand, order, run])
    db.flush()
    s = dict(gone_case=gone_case, orphan=orphan, kept_case=kept_case, held_case=held_case,
                found=found, paper=paper, held=held, so=so, doc=doc, dl=dl, ev=ev, cand=cand,
                order=order, run=run)
    for v in s.values():  # ids stay readable after the row is deleted
        v.__dict__["_id"] = v.id
    return s


def _gone(env, s):
    return {k: not _exists(env.db, type(s[k]), s[k].__dict__["_id"]) for k in
            ("gone_case", "orphan", "found", "so", "doc", "dl", "ev", "cand", "order", "run")}


def test_dry_run_lists_the_set_and_deletes_nothing(env, monkeypatch, capsys):
    s = _seed(env)
    p = reset_dev.plan(env.db, env.org)
    assert {s["found"].id} <= set(p["notices"]) and s["paper"].id not in p["notices"]
    assert s["held"].id in p["kept_legal_hold"] and s["held"].id not in p["notices"]
    assert {s["gone_case"].id, s["orphan"].id} <= set(p["orphan_cases"])
    assert not {s["kept_case"].id, s["held_case"].id} & set(p["orphan_cases"])
    assert s["cand"].id in p["candidates"] and s["order"].id in p["orders"]
    assert s["run"].id in p["sync_runs"] and s["doc"].id in p["documents"]
    assert not any(_gone(env, s).values())


def test_apply_deletes_exactly_the_set_keeps_audit_and_is_idempotent(env):
    s = _seed(env)
    key = s["so"].storage_key
    before = env.db.scalar(select(func.count()).select_from(AuditLog))
    counts, keys = reset_dev.apply(env.db, env.org)
    env.db.expire_all()
    assert all(_gone(env, s).values()), _gone(env, s)
    assert key in keys
    for kept in ("paper", "held", "kept_case", "held_case"):
        assert _exists(env.db, type(s[kept]), s[kept].__dict__["_id"]), kept
    assert counts["notices"] >= 1 and counts["kept_legal_hold"] >= 1
    audit = env.db.scalar(select(AuditLog).where(AuditLog.action == "notices.dev_reset")
                          .order_by(AuditLog.created_at.desc()))
    assert env.db.scalar(select(func.count()).select_from(AuditLog)) == before + 1
    assert audit.metadata_json["notices"] == counts["notices"]
    again, keys2 = reset_dev.apply(env.db, env.org)
    assert keys2 == [] and again["notices"] == 0 and again["orphan_cases"] == 0
    assert env.db.scalar(select(func.count()).select_from(AuditLog)) == before + 1  # no-op: no audit row


def test_production_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(settings, "environment", "production")
    assert reset_dev.main(["--apply"]) == 2
