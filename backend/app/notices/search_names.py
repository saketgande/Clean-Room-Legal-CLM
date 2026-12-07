"""Search names (spec 018 addendum A1): the entity's other names, the same list Admin edits.

Code makes spelling variants; the AI only suggests; a person ticks and saves. Saving goes
through parties.service so validation and audit are identical to Admin."""

from __future__ import annotations

import logging
import re
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import func, select

from app.notices import schemas as s
from app.notices.checks import normalize_entity_name
from app.parties import service as parties
from app.parties.models import LegalEntity

logger = logging.getLogger(__name__)
MAX_VARIANTS = 20
TOO_BROAD = "Too broad: would match other parties' cases."
_KIND = {"court": "court_record", "rule": "spelling", "ai": "spelling"}

# Each legal-suffix spelling the others are swapped for. Longest first so "Private Limited"
# is not read as "Private" + "Limited".
_SUFFIX_FORMS = [
    ["Private Limited", "Pvt Ltd", "Pvt. Ltd.", "P. Ltd"],
    ["Limited", "Ltd", "Ltd."],
    ["LLP", "L.L.P."],
]


def _entity(row: LegalEntity) -> s.SearchNamesEntity:
    return s.SearchNamesEntity(id=row.id, name=row.name, aliases=list(row.aliases or []),
                               updated_at=row.updated_at)


def _get(db, org_id: str, entity_id: str) -> LegalEntity:
    row = parties.get(db, org_id=org_id, kind="legal_entity", record_id=entity_id)
    if row is None or not row.active:
        raise HTTPException(404, "Entity not found")
    return row


def list_entities(db, org_id: str) -> list[s.SearchNamesEntity]:
    rows = db.scalars(select(LegalEntity).where(
        LegalEntity.org_id == org_id, LegalEntity.active.is_(True)).order_by(func.lower(LegalEntity.name)))
    return [_entity(r) for r in rows]


def resolve(db, org_id: str, name: str) -> s.SearchNamesResolve:
    key = normalize_entity_name(name)
    hits = [e for e in list_entities(db, org_id)
            if any(normalize_entity_name(n) == key for n in (e.name, *e.aliases))] if key else []
    # Several matches: a person must pick from the list, so we do not guess.
    return s.SearchNamesResolve(entity=hits[0] if len(hits) == 1 else None, normalized=key)


def create_entity(db, user, name: str) -> s.SearchNamesEntity:
    if resolve(db, user.org_id, name).entity is not None:
        raise HTTPException(409, "An entity with that name already exists")
    out = parties.create(db, actor=user, kind="legal_entity", payload=SimpleNamespace(name=name))
    return _entity(_get(db, user.org_id, out["id"]))


def rule_variants(name: str) -> list[str]:
    """Pure spelling variants: suffix swaps, & / and, dots, leading "The", spacing."""
    base = " ".join((name or "").split())
    seen = {base.lower()}
    out: list[str] = []

    def add(v: str) -> None:
        v = " ".join(v.split())
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)

    pool = [base]
    for forms in _SUFFIX_FORMS:
        m = next((m for f in forms if (m := re.search(rf"\s{re.escape(f)}$", base, re.IGNORECASE))), None)
        if m:
            pool += [f"{base[:m.start()]} {g}" for g in forms]
            break
    if re.search(r"&|\band\b", base, re.IGNORECASE):
        pool += [re.sub(r"\s*&\s*", " and ", p) if "&" in p else re.sub(r"\band\b", "&", p, flags=re.IGNORECASE)
                 for p in pool]
    pool += [re.sub(r"^the\s+", "", p, flags=re.IGNORECASE) for p in pool if re.match(r"the\s", p, re.IGNORECASE)]
    for p in list(pool):
        add(p)
        add(re.sub(r"\.", "", p))  # without dots: "Pvt. Ltd." -> "Pvt Ltd"
    return out[:MAX_VARIANTS]


def ai_aliases(db, org_id: str, user_id: str | None, name: str) -> list[tuple[str, str | None, str]]:
    from app.ai.gateway import AICallContext, gateway_for

    prompt = f"Company name: {name}"
    data = gateway_for(None).structured_sync(
        db, "entity_alias_agent", ctx=AICallContext(org_id=org_id, user_id=user_id),
        user_prompt=prompt, log_input={"user_prompt": prompt},
    ).data
    return [(a.name, a.note, a.kind) for a in data.aliases]


def _court_names(db, org_id: str, entity_id: str) -> list[tuple[str, int]]:
    """How courts already wrote this entity's name: matched_party of its discovery candidates."""
    from app.notices.court.models import CourtCaseCandidate as C
    rows = db.execute(select(C.matched_party, func.count()).where(
        C.org_id == org_id, C.purpose == "discovery", C.legal_entity_id == entity_id,
        C.matched_party.is_not(None)).group_by(C.matched_party).order_by(func.count().desc())).all()
    return [(n, c) for n, c in rows]


def suggest(db, user, entity_id: str) -> s.AliasSuggestions:
    row = _get(db, user.org_id, entity_id)
    taken = {row.name.lower(), *(a.lower() for a in row.aliases or [])}
    out: list[s.AliasSuggestion] = []

    def add(n: str, source: str, note: str | None = None, kind: str | None = None) -> None:
        n = " ".join((n or "").split())[:200]
        if n and n.lower() not in taken:
            taken.add(n.lower())
            key = normalize_entity_name(n)
            # One word or under 6 letters would bring in other people's cases: offered, not ticked.
            broad = not (len(key.split()) > 1 and len(key) >= 6)
            out.append(s.AliasSuggestion(
                name=n, source=source, preselected=not broad,
                kind="too_broad" if broad else kind or _KIND[source],
                note=TOO_BROAD if broad else note))

    ours = {normalize_entity_name(n) for n in (row.name, *(row.aliases or []))}
    for n, seen in _court_names(db, user.org_id, row.id):
        if normalize_entity_name(n) in ours:
            continue
        add(n, "court", f"Seen in {seen} court record{'s' if seen != 1 else ''}")
    for v in rule_variants(row.name):
        add(v, "rule")
    ai_ok, message = True, None
    try:
        for n, note, kind in ai_aliases(db, user.org_id, user.id, row.name):
            add(n, "ai", note, kind)
    except Exception:
        # Never block: the code-made variants still go back.
        logger.warning("entity_alias_agent failed", exc_info=True)
        ai_ok, message = False, "AI suggestions are unavailable right now; showing spelling variants only."
    return s.AliasSuggestions(entity_id=row.id, suggestions=out, ai_available=ai_ok, ai_message=message)


def save(db, user, entity_id: str, aliases: list[str]) -> s.SearchNamesSaved:
    row = _get(db, user.org_id, entity_id)
    old = list(row.aliases or [])
    parties.update(db, actor=user, kind="legal_entity", record_id=entity_id,
                   payload=SimpleNamespace(model_dump=lambda **_: {"aliases": aliases}))
    db.refresh(row)
    before, after = {a.lower() for a in old}, {a.lower() for a in row.aliases or []}
    added = [a for a in row.aliases if a.lower() not in before]
    removed = [a for a in old if a.lower() not in after]
    return s.SearchNamesSaved(entity=_entity(row), added=added, removed=removed)  # never searches (A3: a person starts it)
