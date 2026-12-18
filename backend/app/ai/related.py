"""What is linked to one record: the knowledge graph as plain database links.

``related(db, user, kind=..., record_id=...)`` answers "everything linked to this counterparty, contract,
request, notice or trademark" from links the database already holds (foreign keys, ids kept in a record,
the contract brain's lineage edges) and says, per item, which link it came from. Every item passes the
same access rule as its own page: a contract the user cannot open is never shown or named (only counted),
a request outside their queue, a notice outside their visibility, a module they have no permission for.
Depth 1 only. Kept free of the chat so any feature can reuse it.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.rbac import has_permission

KINDS = ("counterparty", "contract", "request", "notice", "trademark")

# Links a person might expect that no table records yet; said in the answer so silence is not read as "none".
NOT_TRACKED = {
    "counterparty": ["notices are matched to a counterparty by name only (a notice stores no counterparty id)"],
    "contract": ["amendments and SOW/DPA parents are inferred by the contract brain unless the request named the parent",
                 "notices are not linked to contracts"],
    "request": [],
    "notice": ["a notice is not linked to a contract; contracts here only share the counterparty's name"],
    "trademark": ["owner, related documents and oppositions/disputes are not linked to a trademark"],
}


def _item(kind: str, rid: str, title: str | None, via: str, link: str, **extra: Any) -> dict:
    return {"kind": kind, "id": rid, "title": title, "via": via, "link": link, **extra}


class _Scope:
    """What this user may see, module by module, using each module's own filter."""

    def __init__(self, db: Session, user: User):
        self.db, self.user = db, user
        perms = user.permission_values
        self.contracts = has_permission(perms, "contract:read")
        self.requests = has_permission(perms, "intake:create")
        self.trademarks = has_permission(perms, "trademark:read")
        self.parties = has_permission(perms, "intake:create")
        self.notices = has_permission(perms, "notice:assigned") and _screen_open(db, user, "notices")
        self.hidden_contracts = 0

    def contract_rows(self, ids, via: str | dict) -> list[dict]:
        """The contracts among ``ids`` the user can open; the rest are only counted."""
        from app.contracts.access import accessible_contract_filter
        from app.contracts.models import Contract

        ids = {i for i in ids if i}
        if not ids:
            return []
        rows = []
        if self.contracts:
            rows = self.db.scalars(select(Contract).where(
                Contract.org_id == self.user.org_id, Contract.deleted_at.is_(None), Contract.id.in_(ids),
                accessible_contract_filter(self.user))).all()
        self.hidden_contracts += len(ids) - len(rows)
        return [_item("contract", c.id, c.title, via[c.id] if isinstance(via, dict) else via, f"/contracts/{c.id}",
                      status=c.lifecycle_stage, counterparty=c.counterparty_name) for c in rows]

    def request_rows(self, where, via: str) -> list[dict]:
        from app.intake.models import IntakeRequest
        from app.intake.service import _accessible

        if not self.requests:
            return []
        rows = self.db.scalars(select(IntakeRequest).where(_accessible(self.user), where)
                               .order_by(IntakeRequest.submitted_at.desc()).limit(25)).all()
        return [_item("request", r.id, f"{r.ref} {r.subject or r.type_label}", via, f"/intake?open={r.id}",
                      status=r.status) for r in rows]

    def notice_rows(self, where, via: str) -> list[dict]:
        from app.notices.access import visible_filter
        from app.notices.models import Notice

        if not self.notices:
            return []
        rows = self.db.scalars(select(Notice).where(visible_filter(self.db, self.user), where)
                               .order_by(Notice.created_at.desc()).limit(25)).all()
        return [_item("notice", n.id, f"{n.ref} {n.subject or ''}".strip(), via, f"/notices/{n.id}",
                      status=n.status) for n in rows]

    def trademark_rows(self, where, via: str) -> list[dict]:
        from app.trademarks.models import Trademark

        if not self.trademarks:
            return []
        rows = self.db.scalars(select(Trademark).where(
            Trademark.org_id == self.user.org_id, Trademark.deleted_at.is_(None), where).limit(25)).all()
        return [_item("trademark", t.id, t.name, via, f"/trademarks/{t.id}", status=t.status) for t in rows]

    def counterparty_row(self, party_id: str | None, via: str) -> list[dict]:
        from app.parties.models import Counterparty

        if not (self.parties and party_id):
            return []
        cp = self.db.get(Counterparty, party_id)
        if cp is None or cp.org_id != self.user.org_id:
            return []
        return [_item("counterparty", cp.id, cp.name, via, "/admin", jurisdiction=cp.jurisdiction)]


def _screen_open(db: Session, user: User, screen: str) -> bool:
    # Resolve without the denial audit row a refused page load writes: this only decides what to list.
    from app.core.screen_access import LEVEL_RANK, resolve_screen_access

    return resolve_screen_access(db, user=user, screen_code=screen).rank >= LEVEL_RANK["VIEW"]


def _group(items: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    seen: set[tuple[str, str]] = set()
    for it in items:
        key = (it["kind"], it["id"])
        if key in seen:
            continue
        seen.add(key)
        out.setdefault({"counterparty": "counterparties", "party": "parties"}.get(it["kind"], it["kind"] + "s"), []).append(it)
    return out


def related(db: Session, user: User, *, kind: str, record_id: str) -> dict:
    if kind not in KINDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"kind must be one of {', '.join(KINDS)}.")
    sc = _Scope(db, user)
    root, items = globals()[f"_{kind}"](db, user, sc, (record_id or "").strip())
    out = {"kind": kind, **root, "related": _group(items), "not_tracked": NOT_TRACKED[kind]}
    if sc.hidden_contracts:
        out["hidden"] = f"{sc.hidden_contracts} linked contract(s) you can't open"
    return out


def _counterparty(db, user, sc: _Scope, rid: str):
    from app.contracts.models import Contract, ContractParty
    from app.intake.models import IntakeRequest
    from app.notices.models import Notice
    from app.parties.models import Counterparty

    if not sc.parties:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You don't have access to the parties register.")
    cp = db.scalar(select(Counterparty).where(Counterparty.org_id == user.org_id, or_(
        Counterparty.id == rid, func.lower(Counterparty.name) == rid.lower())).limit(1))
    if cp is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No counterparty '{rid}'.")
    name = cp.name.lower()
    by_id = set(db.scalars(select(Contract.id).where(Contract.org_id == user.org_id, Contract.counterparty_id == cp.id)))
    by_name = set(db.scalars(select(Contract.id).where(Contract.org_id == user.org_id,
                                                       func.lower(Contract.counterparty_name) == name))) - by_id
    by_party = set(db.scalars(select(ContractParty.contract_id).where(
        ContractParty.org_id == user.org_id, func.lower(ContractParty.name) == name))) - by_id - by_name
    via = {**dict.fromkeys(by_id, "counterparty on the contract"), **dict.fromkeys(by_name, "counterparty name on the contract"),
           **dict.fromkeys(by_party, "a party to the contract")}
    items = sc.contract_rows(via, via)
    items += sc.request_rows(IntakeRequest.counterparty_id == cp.id, "counterparty on the request")
    items += sc.notice_rows(func.lower(Notice.counterparty_name) == name, "counterparty name on the notice")
    return {"id": cp.id, "title": cp.name, "link": "/admin"}, items


def _contract(db, user, sc: _Scope, rid: str):
    from app.approvals.models import ApprovalRequest
    from app.contract_brain.models import KnowledgeEdge, KnowledgeNode
    from app.contracts.models import ContractParty
    from app.contracts.service import ContractService
    from app.intake.models import IntakeRequest
    from app.obligations.models import Obligation
    from app.renewals.models import RenewalEvent
    from app.signatures.models import SignatureRequest

    c = ContractService(db).get_contract_for_user(contract_id=rid, user=user)  # the page's own gate
    link = f"/contracts/{c.id}"
    items = sc.counterparty_row(c.counterparty_id, "counterparty on the contract")
    items += [_item("party", p.id, p.name, "a party to the contract", link, role=p.party_type)
              for p in db.scalars(select(ContractParty).where(ContractParty.contract_id == c.id)).all()]
    items += sc.request_rows(IntakeRequest.contract_id == c.id, "the request this contract was made for")
    obligations = db.scalars(select(Obligation).where(Obligation.contract_id == c.id)
                             .order_by(Obligation.due_date.asc().nulls_last()).limit(20)).all()
    items += [_item("obligation", o.id, o.description[:120], "an obligation in the contract", "/obligations",
                    status=o.status, due_date=o.due_date.isoformat() if o.due_date else None) for o in obligations]
    items += [_item("renewal", r.id, f"Renewal {r.expiration_date or 'date not set'}", "the contract's renewal",
                    "/renewals", status=r.decision)
              for r in db.scalars(select(RenewalEvent).where(RenewalEvent.contract_id == c.id)).all()]
    items += [_item("approval", a.id, f"Approval step {a.step_order}", "an approval of the contract", link,
                    status=a.status)
              for a in db.scalars(select(ApprovalRequest).where(ApprovalRequest.contract_id == c.id)
                                  .order_by(ApprovalRequest.created_at.desc()).limit(10)).all()]
    items += [_item("signature", s.id, "Signature request", "a signature request for the contract", link,
                  status=s.status)
              for s in db.scalars(select(SignatureRequest).where(SignatureRequest.contract_id == c.id)
                                  .order_by(SignatureRequest.created_at.desc()).limit(5)).all()]
    # Lineage: the contract brain's governed_by / supersedes edges between contract nodes, either way round.
    hubs = select(KnowledgeNode.id).where(KnowledgeNode.contract_id == c.id, KnowledgeNode.node_type == "contract")
    edges = db.scalars(select(KnowledgeEdge).where(
        KnowledgeEdge.org_id == user.org_id, KnowledgeEdge.is_stale.is_(False),
        KnowledgeEdge.edge_type.in_(("governed_by", "supersedes")),
        or_(KnowledgeEdge.from_node_id.in_(hubs), KnowledgeEdge.to_node_id.in_(hubs)))).all()
    nodes = {n.id: n.contract_id for n in db.scalars(select(KnowledgeNode).where(KnowledgeNode.id.in_(
        {e.from_node_id for e in edges} | {e.to_node_id for e in edges})))} if edges else {}
    via: dict[str, str] = {}
    for e in edges:
        child, parent = nodes.get(e.from_node_id), nodes.get(e.to_node_id)
        guess = " (inferred)" if (e.properties or {}).get("inferred") else ""
        if child == c.id and parent:
            via[parent] = f"this contract is {e.edge_type.replace('_', ' ')} it{guess}"
        elif parent == c.id and child:
            via[child] = f"it is {e.edge_type.replace('_', ' ')} this contract{guess}"
    parent_id = (c.metadata_json or {}).get("parent_contract_id")
    if parent_id and parent_id != c.id:
        via.setdefault(parent_id, "the parent contract named on its request")
    via.pop(c.id, None)
    items += sc.contract_rows(via, via)
    return {"id": c.id, "title": c.title, "status": c.lifecycle_stage, "link": link}, items


def _request(db, user, sc: _Scope, rid: str):
    from app.approvals.models import ApprovalRequest
    from app.intake.models import IntakeRequest
    from app.intake.service import _accessible
    from app.notices.models import Notice
    from app.trademarks.models import Trademark
    from app.workflows.service import get_run_for_request

    r = db.scalar(select(IntakeRequest).where(_accessible(user), or_(IntakeRequest.id == rid, IntakeRequest.ref == rid)))
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Intake request '{rid}' not found")
    run = get_run_for_request(db, request_id=r.id, org_id=user.org_id)
    contract_id = r.contract_id or (run.contract_id if run else None)
    items = sc.contract_rows({contract_id}, "the contract made for this request")
    items += sc.counterparty_row(r.counterparty_id, "counterparty on the request")
    items += sc.notice_rows(Notice.id == r.notice_id, "the notice this request was raised from") if r.notice_id else []
    items += sc.notice_rows(Notice.intake_request_id == r.id, "a notice moved to this request")
    items += sc.trademark_rows(Trademark.source_intake_request_id == r.id, "the trademark this request clears")
    items += [_item("approval", a.id, f"Approval step {a.step_order}", "an approval of the request",
                    f"/intake?open={r.id}", status=a.status)
              for a in db.scalars(select(ApprovalRequest).where(ApprovalRequest.intake_request_id == r.id)).all()]
    return {"id": r.id, "title": f"{r.ref} {r.subject or r.type_label}", "status": r.status,
            "link": f"/intake?open={r.id}"}, items


def _notice(db, user, sc: _Scope, rid: str):
    from app.contracts.models import Contract
    from app.intake.models import IntakeRequest
    from app.notices import access
    from app.parties.models import Counterparty

    if not sc.notices:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You don't have access to notices.")
    n = access.get_visible_notice(db, user, rid)  # 404 outside the user's visibility, as on the page
    items = sc.request_rows(IntakeRequest.id == n.intake_request_id, "the legal request it was moved to") \
        if n.intake_request_id else []
    items += sc.request_rows(IntakeRequest.notice_id == n.id, "a request raised from this notice")
    if n.counterparty_name:
        name = n.counterparty_name.lower()
        if sc.parties:
            cp = db.scalar(select(Counterparty).where(Counterparty.org_id == user.org_id,
                                                      func.lower(Counterparty.name) == name).limit(1))
            items += sc.counterparty_row(cp.id if cp else None, "the counterparty's name on the notice")
        same = set(db.scalars(select(Contract.id).where(Contract.org_id == user.org_id,
                                                        func.lower(Contract.counterparty_name) == name).limit(25)))
        items += sc.contract_rows(same, "same counterparty name (not a recorded link)")
    return {"id": n.id, "title": f"{n.ref} {n.subject or ''}".strip(), "status": n.status,
            "link": f"/notices/{n.id}"}, items


def _trademark(db, user, sc: _Scope, rid: str):
    from app.intake.models import IntakeRequest
    from app.trademarks.clearance_models import TrademarkSearchRun
    from app.trademarks.service import TrademarksService

    if not sc.trademarks:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You don't have access to trademarks.")
    t = TrademarksService(db).get_trademark_for_user(trademark_id=rid, user=user)
    items = sc.request_rows(IntakeRequest.id == t.source_intake_request_id, "its clearance request") \
        if t.source_intake_request_id else []
    runs = db.scalar(select(func.count()).select_from(TrademarkSearchRun).where(
        TrademarkSearchRun.org_id == user.org_id, TrademarkSearchRun.trademark_id == t.id)) or 0
    return {"id": t.id, "title": t.name, "status": t.status, "link": f"/trademarks/{t.id}",
            "clearance_searches": runs}, items
