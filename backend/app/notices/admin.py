"""Notice categories and routing rules: what an administrator maintains (spec 018,
FR-017..FR-019). Routes are thin and call these; each mutation writes an audit row
and commits. Categories and rules are settings, not notices, so no notice_event."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.audit import write_audit_log
from app.intake.models import IntakeTeam
from app.notices import schemas as s
from app.notices.models import NoticeCategory, NoticeRoutingRule
from app.parties.models import LegalEntity

# Commercial categories of the old register first, then court and statutory ones.
DEFAULT_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("demand", "Demand"),
    ("cease_and_desist", "Cease and desist"),
    ("breach", "Breach"),
    ("termination", "Termination"),
    ("statutory", "Statutory"),
    ("recovery", "Recovery"),
    ("infringement", "Infringement"),
    ("civil_lawsuit", "Civil lawsuit"),
    ("employment_claim", "Employment claim"),
    ("consumer_complaint", "Consumer complaint"),
    ("subpoena", "Subpoena"),
    ("court_summons", "Court summons"),
    ("tribunal_notice", "Tribunal notice"),
    ("wage_garnishment", "Wage garnishment"),
    ("tax_levy", "Tax levy"),
    ("cheque_dishonour", "Cheque dishonour"),
    ("regulatory_notice", "Regulatory notice"),
    ("other", "Other"),
)


def ensure_default_categories(db: Session, org_id: str) -> list[NoticeCategory]:
    """Add any default category the org lacks (by key or name). Idempotent; flushes,
    the caller commits. An admin's rename or deactivation is never undone."""
    have = db.scalars(select(NoticeCategory).where(NoticeCategory.org_id == org_id)).all()
    keys = {c.key for c in have}
    names = {c.name.lower() for c in have}
    created = []
    for i, (key, name) in enumerate(DEFAULT_CATEGORIES):
        if key in keys or name.lower() in names:
            continue
        row = NoticeCategory(org_id=org_id, key=key, name=name, sort_order=(i + 1) * 10)
        db.add(row)
        created.append(row)
    if created:
        db.flush()
    return created


# ------------------------------------------------------------------ categories


def list_categories(db: Session, org_id: str) -> list[s.NoticeCategory]:
    # Commit the defaults the first time they are made: the GET route never commits, so without
    # this every read minted fresh ids that were rolled back and no pick ever pointed at a saved row.
    try:
        if ensure_default_categories(db, org_id):
            db.commit()
    except IntegrityError:  # two first reads raced; the other one saved them
        db.rollback()
    rows = db.scalars(
        select(NoticeCategory)
        .where(NoticeCategory.org_id == org_id)
        .order_by(NoticeCategory.sort_order, NoticeCategory.created_at)
    ).all()
    return [s.NoticeCategory.model_validate(r) for r in rows]


def _category(db: Session, org_id: str, category_id: str) -> NoticeCategory:
    row = db.get(NoticeCategory, category_id)
    if row is None or row.org_id != org_id:
        raise HTTPException(404, "Category not found")
    return row


def _name_taken(db: Session, org_id: str, name: str, *, except_id: str | None = None) -> bool:
    stmt = select(NoticeCategory.id).where(
        NoticeCategory.org_id == org_id, func.lower(NoticeCategory.name) == name.lower()
    )
    if except_id:
        stmt = stmt.where(NoticeCategory.id != except_id)
    return db.scalar(stmt) is not None


def create_category(db: Session, user: User, payload: s.NoticeCategoryCreate) -> s.NoticeCategory:
    ensure_default_categories(db, user.org_id)
    name = " ".join(payload.name.split())
    if not name:
        raise HTTPException(422, "Name is required")
    if db.scalar(select(NoticeCategory.id).where(
            NoticeCategory.org_id == user.org_id, NoticeCategory.key == payload.key)):
        raise HTTPException(409, f'A category with the key "{payload.key}" already exists')
    if _name_taken(db, user.org_id, name):
        raise HTTPException(409, f'A category called "{name}" already exists')
    top = db.scalar(select(func.max(NoticeCategory.sort_order)).where(
        NoticeCategory.org_id == user.org_id))
    row = NoticeCategory(
        org_id=user.org_id, key=payload.key, name=name, description=payload.description,
        sort_order=(top or 0) + 10, created_by_user_id=user.id, updated_by_user_id=user.id,
    )
    db.add(row)
    db.flush()
    write_audit_log(db, action="notice_category.created", resource_type="notice_category",
                    resource_id=row.id, org_id=user.org_id, actor_user_id=user.id,
                    after={"key": row.key, "name": row.name})
    db.commit()
    return s.NoticeCategory.model_validate(row)


def patch_category(db: Session, user: User, category_id: str,
                   payload: s.NoticeCategoryPatch) -> s.NoticeCategory:
    row = _category(db, user.org_id, category_id)
    data = payload.model_dump(exclude_unset=True)
    before = {"name": row.name, "description": row.description, "active": row.active}
    if data.get("name") is not None:
        name = " ".join(data["name"].split())
        if not name:
            raise HTTPException(422, "Name is required")
        if _name_taken(db, user.org_id, name, except_id=row.id):
            raise HTTPException(409, f'A category called "{name}" already exists')
        row.name = name
    if "description" in data:
        row.description = data["description"]
    if data.get("active") is not None:
        row.active = data["active"]
    row.updated_by_user_id = user.id
    db.flush()
    write_audit_log(db, action="notice_category.updated", resource_type="notice_category",
                    resource_id=row.id, org_id=user.org_id, actor_user_id=user.id, before=before,
                    after={"name": row.name, "description": row.description, "active": row.active})
    db.commit()
    return s.NoticeCategory.model_validate(row)


def _reorder(db: Session, user: User, model, ids: list[str], resource: str) -> None:
    """Number the rows 10, 20, ... in the order given. The ids must be exactly the
    org's set, so a stale screen cannot silently drop or invent a row."""
    rows = {r.id: r for r in db.scalars(select(model).where(model.org_id == user.org_id))}
    if len(set(ids)) != len(ids) or set(ids) != set(rows):
        raise HTTPException(422, "The order must list every item exactly once")
    for i, rid in enumerate(ids):
        rows[rid].sort_order = (i + 1) * 10
        rows[rid].updated_by_user_id = user.id
    db.flush()
    write_audit_log(db, action=f"{resource}.reordered", resource_type=resource,
                    org_id=user.org_id, actor_user_id=user.id, after={"ids": ids})


def reorder_categories(db: Session, user: User, ids: list[str]) -> list[s.NoticeCategory]:
    ensure_default_categories(db, user.org_id)
    _reorder(db, user, NoticeCategory, ids, "notice_category")
    db.commit()
    return list_categories(db, user.org_id)


# ----------------------------------------------------------------------- rules


def _specificity(rule: NoticeRoutingRule) -> int:
    return sum(v is not None for v in (rule.cond_category_id, rule.cond_legal_entity_id,
                                       rule.cond_court_level, rule.cond_priority))


def serialize_rule(db: Session, rule: NoticeRoutingRule) -> s.NoticeRoutingRule:
    cat = db.get(NoticeCategory, rule.cond_category_id) if rule.cond_category_id else None
    ent = db.get(LegalEntity, rule.cond_legal_entity_id) if rule.cond_legal_entity_id else None
    team = db.get(IntakeTeam, rule.team_id)
    return s.NoticeRoutingRule(
        id=rule.id, name=rule.name,
        category=s.NoticeCategoryRef.model_validate(cat) if cat else None,
        legal_entity=s.NamedRef(id=ent.id, name=ent.name) if ent else None,
        court_level=rule.cond_court_level, match_priority=rule.cond_priority,
        team=s.NamedRef(id=team.id, name=team.name),
        ack_limit_minutes=rule.ack_limit_minutes, priority=rule.priority,
        sort_order=rule.sort_order, active=rule.active, specificity=_specificity(rule),
        created_at=rule.created_at, updated_at=rule.updated_at,
    )


def list_rules(db: Session, org_id: str) -> list[s.NoticeRoutingRule]:
    rows = db.scalars(
        select(NoticeRoutingRule).where(NoticeRoutingRule.org_id == org_id)
        .order_by(NoticeRoutingRule.sort_order, NoticeRoutingRule.created_at)
    ).all()
    return [serialize_rule(db, r) for r in rows]


def _in_org(db: Session, model, org_id: str, row_id: str | None, what: str) -> None:
    if row_id is None:
        return
    row = db.get(model, row_id)
    if row is None or row.org_id != org_id:
        raise HTTPException(404, f"{what} not found")


def _check_refs(db: Session, org_id: str, *, team_id, category_id, legal_entity_id) -> None:
    _in_org(db, IntakeTeam, org_id, team_id, "Team")
    _in_org(db, NoticeCategory, org_id, category_id, "Category")
    _in_org(db, LegalEntity, org_id, legal_entity_id, "Legal entity")


def create_rule(db: Session, user: User, payload: s.NoticeRoutingRuleCreate) -> s.NoticeRoutingRule:
    _check_refs(db, user.org_id, team_id=payload.team_id, category_id=payload.category_id,
                legal_entity_id=payload.legal_entity_id)
    top = db.scalar(select(func.max(NoticeRoutingRule.sort_order)).where(
        NoticeRoutingRule.org_id == user.org_id))
    rule = NoticeRoutingRule(
        org_id=user.org_id, name=payload.name.strip(), cond_category_id=payload.category_id,
        cond_legal_entity_id=payload.legal_entity_id, cond_court_level=payload.court_level,
        cond_priority=payload.match_priority, team_id=payload.team_id,
        ack_limit_minutes=payload.ack_limit_minutes, priority=payload.priority,
        active=payload.active, sort_order=(top or 0) + 10,
        created_by_user_id=user.id, updated_by_user_id=user.id,
    )
    if not rule.name:
        raise HTTPException(422, "Name is required")
    db.add(rule)
    db.flush()
    write_audit_log(db, action="notice_routing_rule.created", resource_type="notice_routing_rule",
                    resource_id=rule.id, org_id=user.org_id, actor_user_id=user.id,
                    after={"name": rule.name, "team_id": rule.team_id})
    db.commit()
    db.refresh(rule)
    return serialize_rule(db, rule)


# request field -> column; set-semantics, a null clears a condition
_RULE_FIELDS = {
    "name": "name", "category_id": "cond_category_id", "legal_entity_id": "cond_legal_entity_id",
    "court_level": "cond_court_level", "match_priority": "cond_priority", "team_id": "team_id",
    "ack_limit_minutes": "ack_limit_minutes", "priority": "priority", "active": "active",
}
_NOT_NULL = {"name", "team_id", "ack_limit_minutes", "priority", "active"}


def patch_rule(db: Session, user: User, rule_id: str,
               payload: s.NoticeRoutingRulePatch) -> s.NoticeRoutingRule:
    rule = db.get(NoticeRoutingRule, rule_id)
    if rule is None or rule.org_id != user.org_id:
        raise HTTPException(404, "Routing rule not found")
    data = payload.model_dump(exclude_unset=True)
    for f in _NOT_NULL & data.keys():
        if data[f] is None:
            raise HTTPException(422, f"{f} cannot be cleared")
    _check_refs(db, user.org_id, team_id=data.get("team_id"), category_id=data.get("category_id"),
                legal_entity_id=data.get("legal_entity_id"))
    cols = list(_RULE_FIELDS.values())
    before = {c: getattr(rule, c) for c in cols}
    for f, v in data.items():
        setattr(rule, _RULE_FIELDS[f], v.strip() if f == "name" else v)
    rule.updated_by_user_id = user.id
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(422, "That rule is not valid") from exc
    write_audit_log(db, action="notice_routing_rule.updated", resource_type="notice_routing_rule",
                    resource_id=rule.id, org_id=user.org_id, actor_user_id=user.id, before=before,
                    after={c: getattr(rule, c) for c in cols})
    db.commit()
    db.refresh(rule)
    return serialize_rule(db, rule)


def reorder_rules(db: Session, user: User, ids: list[str]) -> list[s.NoticeRoutingRule]:
    _reorder(db, user, NoticeRoutingRule, ids, "notice_routing_rule")
    db.commit()
    return list_rules(db, user.org_id)
