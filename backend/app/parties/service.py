"""Search, create and edit legal entities and counterparties."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.audit import write_audit_log, write_timeline_event
from app.parties.models import Counterparty, LegalEntity

_MODELS = {"legal_entity": LegalEntity, "counterparty": Counterparty}
_FIELDS = {
    "legal_entity": ("name", "jurisdiction", "registered_address", "authorised_signatory", "aliases",
                     "active"),
    "counterparty": ("name", "jurisdiction", "address", "contact_email", "active"),
}


def serialize(row) -> dict:
    kind = "legal_entity" if isinstance(row, LegalEntity) else "counterparty"
    out = {"id": row.id, "source": row.source, "external_ref": row.external_ref,
           "created_at": row.created_at, "updated_at": row.updated_at}
    out.update({f: getattr(row, f) for f in _FIELDS[kind]})
    if kind == "legal_entity":
        out["aliases"] = list(row.aliases or [])
    return out


def search(db: Session, *, actor: User, kind: str, q: str = "", include_inactive: bool = False,
           limit: int = 20) -> list[dict]:
    model = _MODELS[kind]
    stmt = select(model).where(model.org_id == actor.org_id)
    if not include_inactive:
        stmt = stmt.where(model.active.is_(True))
    q = (q or "").strip()
    if q:
        # Contains-match, so "acme" finds "The Acme Corporation".
        stmt = stmt.where(func.lower(model.name).contains(q.lower()))
    rows = db.scalars(stmt.order_by(func.lower(model.name)).limit(min(max(limit, 1), 200))).all()
    return [serialize(r) for r in rows]


def get(db: Session, *, org_id: str, kind: str, record_id: str | None):
    """The record, or None if it doesn't exist in this organisation."""
    if not record_id:
        return None
    row = db.get(_MODELS[kind], record_id)
    return row if row is not None and row.org_id == org_id else None


def _clean_name(name: str | None) -> str:
    cleaned = " ".join((name or "").split())
    if not cleaned:
        raise HTTPException(422, "Name is required")
    return cleaned[:200]


# What a new counterparty must have on its record: where it is (the governing law and the contract's parties
# depend on it) and a way to reach it. Editing an older record that lacks them is still allowed.
_COUNTERPARTY_REQUIRED = (("jurisdiction", "a jurisdiction"), ("contact_email", "a contact email"))


def _require_counterparty_details(payload) -> None:
    missing = [phrase for field, phrase in _COUNTERPARTY_REQUIRED if not (getattr(payload, field, None) or "").strip()]
    if missing:
        raise HTTPException(422, f"A new counterparty needs {' and '.join(missing)}")


MAX_ALIASES, MAX_ALIAS_LEN = 20, 200


def clean_aliases(aliases) -> list[str]:
    """Other names we are served under: trimmed, no blanks, no case-insensitive repeats."""
    if not isinstance(aliases, list) or len(aliases) > MAX_ALIASES:
        raise HTTPException(422, f"Aliases must be a list of at most {MAX_ALIASES} names")
    out: list[str] = []
    for raw in aliases:
        name = " ".join(str(raw or "").split())
        if not name:
            raise HTTPException(422, "An alias cannot be blank")
        if len(name) > MAX_ALIAS_LEN:
            raise HTTPException(422, f"An alias can be at most {MAX_ALIAS_LEN} characters")
        if name.lower() in {a.lower() for a in out}:
            raise HTTPException(422, f'The alias "{name}" is listed twice')
        out.append(name)
    return out


def our_entity_named(db: Session, org_id: str, name: str | None) -> str | None:
    """Our legal entity this name is (its name or an alias, normalized), else None. An AI reading a document
    can't tell our side from theirs, so code checks every counterparty name against our register."""
    from app.notices.checks import match_entity  # local: notices imports parties

    hits = match_entity(db, org_id, name).candidates
    return hits[0][1] if hits else None


def create(db: Session, *, actor: User, kind: str, payload) -> dict:
    model = _MODELS[kind]
    name = _clean_name(payload.name)
    if kind == "counterparty":
        ours = our_entity_named(db, actor.org_id, name)
        if ours:
            raise HTTPException(422, f'"{name}" is our own legal entity ({ours}), not a counterparty')
        _require_counterparty_details(payload)
    existing = db.scalar(select(model).where(model.org_id == actor.org_id,
                                             func.lower(model.name) == name.lower()))
    if existing is not None:
        label = "An entity" if kind == "legal_entity" else "A counterparty"
        raise HTTPException(409, f'{label} called "{existing.name}" already exists — pick it from the list')
    row = model(org_id=actor.org_id, name=name, created_by_user_id=actor.id, updated_by_user_id=actor.id)
    for f in _FIELDS[kind]:
        if f not in ("name", "active", "aliases") and getattr(payload, f, None) is not None:
            setattr(row, f, (getattr(payload, f) or "").strip() or None)
    if kind == "legal_entity":
        row.aliases = clean_aliases(getattr(payload, "aliases", None) or [])
    db.add(row)
    db.flush()
    after = {"name": row.name}
    if kind == "legal_entity":
        after["aliases"] = row.aliases
    write_audit_log(db, action=f"{kind}.created", resource_type=kind, resource_id=row.id,
                    org_id=actor.org_id, actor_user_id=actor.id, after=after)
    write_timeline_event(db, org_id=actor.org_id, resource_type=kind, resource_id=row.id,
                         event_type=f"{kind}.created", title=f"Created {row.name}", actor_user_id=actor.id)
    db.commit()
    db.refresh(row)
    return serialize(row)


def update(db: Session, *, actor: User, kind: str, record_id: str, payload) -> dict:
    row = get(db, org_id=actor.org_id, kind=kind, record_id=record_id)
    if row is None:
        raise HTTPException(404, "Not found")
    before = serialize(row)
    data = payload.model_dump(exclude_unset=True)
    if "name" in data:
        name = _clean_name(data["name"])
        model = _MODELS[kind]
        clash = db.scalar(select(model.id).where(model.org_id == actor.org_id, model.id != row.id,
                                                 func.lower(model.name) == name.lower()))
        if clash:
            raise HTTPException(409, f'"{name}" already exists')
        row.name = name
    for f in _FIELDS[kind]:
        if f == "aliases" and "aliases" in data:
            # null from a client means "none", the same as an empty list
            row.aliases = clean_aliases(data["aliases"] or [])
        elif f in data and f != "name":
            val = data[f]
            setattr(row, f, (val.strip() or None) if isinstance(val, str) else val)
    row.updated_by_user_id = actor.id
    db.flush()
    write_audit_log(db, action=f"{kind}.updated", resource_type=kind, resource_id=row.id,
                    org_id=actor.org_id, actor_user_id=actor.id,
                    before={k: before[k] for k in _FIELDS[kind]},
                    after={k: getattr(row, k) for k in _FIELDS[kind]})
    db.commit()
    db.refresh(row)
    return serialize(row)
