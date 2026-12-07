"""Teams — the one list of groups of people who do the work — plus the
race-safe assignment balancer.

A team owns new requests (the default intake team, or the AI's expertise
match), does workflow review steps, and approves at workflow approval steps.
There are no separate pools or approver groups (merged 2026-09-28).

The balancer (Part 0.15): reject overflow *cycles* at save time, and acquire
member-row locks in deterministic global order (resolve the whole overflow
chain, sort the team ids, lock all their member rows in one FOR UPDATE query)
so two concurrent creates routing to A and B can't deadlock.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.audit import write_audit_log
from app.core.database import utcnow
from app.core.enums import UserStatus
from app.intake.constants import OPEN_STATUSES
from app.intake.models import (
    IntakeRequest,
    IntakeTeam,
    IntakeTeamMember,
)
from app.intake.schemas import TeamMemberSpec

_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


@dataclass
class PoolPick:
    team_id: str
    team_name: str
    user_id: str
    user_name: str
    overflow: bool


DEFAULT_TEAMS: tuple[tuple[str, str, str], ...] = (
    ("legal_counsel", "Legal Counsel", "Contract review, negotiation and legal sign-off."),
    ("paralegals", "Paralegals", "Simple NDAs, first drafts and filing."),
    ("finance", "Finance", "Pricing, payment terms, budget and revenue impact."),
    ("procurement", "Procurement", "Supplier terms and sourcing policy."),
    ("compliance", "Compliance", "Regulatory, privacy and security requirements."),
    ("executive", "Executive", "Final sign-off for high-value or strategic agreements."),
)


class TeamService:
    """Intake teams and the race-safe assignment balancer.

    Part of the DI migration (see backend/DI_MIGRATION.md). Constructed with
    a ``db`` session; every function that took ``db`` first is now a method
    reading ``self.db``.
    """

    def __init__(self, db: Session):
        self.db = db

    def _label(self, uid: str | None) -> str | None:
        db = self.db
        if not uid:
            return None
        u = db.get(User, uid)
        return (u.full_name or u.email) if u else uid

    def ensure_default_teams(self, *, org_id: str, actor_user_id: str | None = None) -> list[IntakeTeam]:
        """Create any default team the org lacks (by key or name) — empty, for an
        admin to fill — and make Legal Counsel the default intake team when none
        is set. Idempotent; the caller commits."""
        db = self.db
        have = db.scalars(select(IntakeTeam).where(IntakeTeam.org_id == org_id)).all()
        keys = {t.key for t in have}
        names = {t.name.lower() for t in have}
        created = []
        for key, name, description in DEFAULT_TEAMS:
            if key in keys or name.lower() in names:
                continue
            t = IntakeTeam(org_id=org_id, key=key, name=name, description=description,
                           created_by_user_id=actor_user_id, updated_by_user_id=actor_user_id)
            db.add(t)
            created.append(t)
        db.flush()
        if not any(t.is_default_intake for t in have):
            counsel = db.scalar(select(IntakeTeam).where(IntakeTeam.org_id == org_id,
                                                         IntakeTeam.key == "legal_counsel"))
            if counsel is not None:
                counsel.is_default_intake = True
                db.flush()  # the session does not autoflush: a read right after must see the default
        return created

    def default_intake_team(self, *, org_id: str) -> IntakeTeam | None:
        db = self.db
        return db.scalar(select(IntakeTeam).where(IntakeTeam.org_id == org_id, IntakeTeam.active.is_(True),
                                                  IntakeTeam.is_default_intake.is_(True)))

    def member_users(self, *, team_id: str | None, org_id: str) -> list[User]:
        """The team's active members as users — who is emailed for, and may
        decide, an approval addressed to the team."""
        db = self.db
        if not team_id:
            return []
        return list(db.scalars(
            select(User).join(IntakeTeamMember, IntakeTeamMember.user_id == User.id)
            .where(IntakeTeamMember.team_id == team_id, IntakeTeamMember.active.is_(True),
                   User.org_id == org_id)
            .order_by(User.id)
        ).all())

    def _uses(self, t: IntakeTeam) -> list[dict]:
        """Where the team is used: default intake, each workflow step naming it, and
        each notice routing rule (a rule's team is RESTRICT: deleting it would orphan the rule)."""
        from app.notices.models import NoticeRoutingRule
        from app.workflows.models import Workflow

        db = self.db
        out = [{"where": "Owner of new requests", "kind": "intake"}] if t.is_default_intake else []
        for wf in db.scalars(select(Workflow).where(Workflow.org_id == t.org_id)).all():
            for st in wf.steps or []:
                if ((st or {}).get("config") or {}).get("team_id") == t.id:
                    out.append({"where": f"{wf.name} · {st.get('name') or 'step'}", "kind": st.get("type"),
                                "stage": st.get("stage")})
        for rule in db.scalars(select(NoticeRoutingRule).where(NoticeRoutingRule.org_id == t.org_id,
                                                               NoticeRoutingRule.team_id == t.id)).all():
            out.append({"where": f"Notice routing · {rule.name}", "kind": "notice_routing"})
        return out

    # --- balancer --------------------------------------------------------------

    def _resolve_chain(self, team_id: str) -> list[IntakeTeam]:
        """The overflow chain starting at team_id, cycle-safe."""
        db = self.db
        chain: list[IntakeTeam] = []
        seen: set[str] = set()
        cur = team_id
        while cur and cur not in seen:
            seen.add(cur)
            t = db.get(IntakeTeam, cur)
            if t is None or not t.active:
                break
            chain.append(t)
            cur = t.overflow_team_id
        return chain

    def team_lead_user_id(self, *, team_id: str) -> str | None:
        """The team's lead: the active lead member whose user is active, else None."""
        return self.db.scalar(
            select(IntakeTeamMember.user_id)
            .join(User, User.id == IntakeTeamMember.user_id)
            .where(IntakeTeamMember.team_id == team_id, IntakeTeamMember.is_lead.is_(True),
                   IntakeTeamMember.active.is_(True), User.status == UserStatus.ACTIVE)
        )

    def pick_from_pool(
        self, *, team_id: str, exclude_user_id: str | None = None, strategy: str | None = None,
        extra_load: Mapping[str, int] | None = None, active_users_only: bool = False,
    ) -> PoolPick | None:
        """The member who takes the next item. ``exclude_user_id`` keeps a person
        from being handed their own request to own. ``strategy`` overrides the team's,
        ``extra_load`` adds other work (e.g. open notices) to each member's count, and
        ``active_users_only`` skips members whose user is not active. Defaults keep
        Legal Intake exactly as it was."""
        db = self.db
        chain = self._resolve_chain(team_id)
        if not chain:
            return None
        team_ids = sorted(t.id for t in chain)
        # Lock ALL member rows across the chain in one deterministic-order query.
        members = db.scalars(
            select(IntakeTeamMember)
            .where(IntakeTeamMember.team_id.in_(team_ids), IntakeTeamMember.active.is_(True))
            .order_by(IntakeTeamMember.team_id, IntakeTeamMember.id)
            .with_for_update()
        ).all()
        if not members:
            return None
        user_ids = {m.user_id for m in members}
        # Open-work counts per member, computed after the lock (same txn).
        counts = dict(
            db.execute(
                select(IntakeRequest.assigned_to_user_id, func.count())
                .where(
                    IntakeRequest.assigned_to_user_id.in_(user_ids),
                    IntakeRequest.status.in_(OPEN_STATUSES),
                )
                .group_by(IntakeRequest.assigned_to_user_id)
            ).all()
        )
        for uid, n in (extra_load or {}).items():
            if uid in user_ids:
                counts[uid] = counts.get(uid, 0) + n
        if active_users_only:
            live = set(db.scalars(select(User.id).where(User.id.in_(user_ids),
                                                        User.status == UserStatus.ACTIVE)).all())
            members = [m for m in members if m.user_id in live]
        by_team: dict[str, list[IntakeTeamMember]] = {}
        for m in members:
            by_team.setdefault(m.team_id, []).append(m)

        for i, t in enumerate(chain):
            elig = [
                m for m in by_team.get(t.id, [])
                if (m.capacity <= 0 or counts.get(m.user_id, 0) < m.capacity)
                and m.user_id != exclude_user_id
            ]
            if not elig:
                continue
            # Deterministic tie-breaks. last_assigned_at NULLS FIRST → never-picked wins.
            # Bind loop vars (t, counts) as defaults so the closure can't drift if this
            # is ever refactored to defer evaluation past the current iteration.
            def key(m: IntakeTeamMember, t=t, counts=counts):
                never = m.last_assigned_at is None
                la = m.last_assigned_at or utcnow()
                if (strategy or t.strategy) == "round_robin":
                    return (0 if never else 1, la, m.user_id)
                return (counts.get(m.user_id, 0), 0 if never else 1, la, m.user_id)

            pick = min(elig, key=key)
            pick.last_assigned_at = utcnow()  # cursor bumped under lock
            return PoolPick(
                team_id=t.id, team_name=t.name, user_id=pick.user_id,
                user_name=self._label(pick.user_id) or pick.user_id, overflow=i > 0,
            )
        return None  # all at capacity, no overflow left → stays unassigned

    # --- CRUD ------------------------------------------------------------------

    def serialize_team(self, t: IntakeTeam) -> dict:
        db = self.db
        overflow = db.get(IntakeTeam, t.overflow_team_id) if t.overflow_team_id else None
        # open counts per member (best-read, no lock)
        ids = {m.user_id for m in t.members}
        counts = dict(
            db.execute(
                select(IntakeRequest.assigned_to_user_id, func.count())
                .where(IntakeRequest.assigned_to_user_id.in_(ids or {""}),
                       IntakeRequest.status.in_(OPEN_STATUSES))
                .group_by(IntakeRequest.assigned_to_user_id)
            ).all()
        ) if ids else {}
        from app.authority.service import authority_limits

        limits = authority_limits(db, org_id=t.org_id, user_ids=ids) or {}
        return {
            "id": t.id, "key": t.key, "name": t.name, "description": t.description,
            "active": t.active, "strategy": t.strategy,
            "overflow_team_id": t.overflow_team_id,
            "overflow_team_name": overflow.name if overflow else None,
            "sort_order": t.sort_order,
            "is_default_intake": bool(t.is_default_intake),
            "used_in": self._uses(t),
            "expertise": t.expertise or [],
            "departments": t.departments or [],
            "members": [
                {"id": m.id, "user_id": m.user_id, "name": self._label(m.user_id) or m.user_id,
                 "capacity": m.capacity, "active": m.active, "is_lead": bool(m.is_lead), "open_count": counts.get(m.user_id, 0),
                 "approve_limit": limits.get(m.user_id)}
                for m in sorted(t.members, key=lambda m: m.id)
            ],
        }

    def list_teams(self, *, org_id: str) -> list[dict]:
        db = self.db
        rows = db.scalars(
            select(IntakeTeam).where(IntakeTeam.org_id == org_id)
            .order_by(IntakeTeam.sort_order, IntakeTeam.name)
        ).all()
        return [self.serialize_team(t) for t in rows]

    def _get_team(self, org_id: str, team_id: str) -> IntakeTeam:
        db = self.db
        t = db.get(IntakeTeam, team_id)
        if t is None or t.org_id != org_id:
            raise HTTPException(404, "Team not found")
        return t

    def _check_no_cycle(self, *, org_id: str, team_id: str | None, overflow_id: str | None) -> None:
        """Walking overflow from overflow_id must never reach team_id (Part 0.15)."""
        db = self.db
        if not overflow_id:
            return
        if overflow_id == team_id:
            raise HTTPException(422, "A team cannot overflow to itself")
        seen: set[str] = set()
        cur = overflow_id
        while cur:
            if cur == team_id:
                raise HTTPException(422, "Overflow chain would form a cycle")
            if cur in seen:
                break
            seen.add(cur)
            t = db.get(IntakeTeam, cur)
            cur = t.overflow_team_id if t else None

    def _apply_members(self, t: IntakeTeam, org_id: str, members: Sequence[TeamMemberSpec]) -> None:
        """Reuse existing IntakeTeamMember rows (update capacity/active in place)
        rather than replacing the whole `t.members` collection with new objects.
        With cascade="all, delete-orphan", wholesale replacement makes SQLAlchemy
        INSERT the new (team_id, user_id) rows before DELETEing the orphaned ones,
        tripping `uq_intake_team_member_team_user` when a save re-submits a member
        already on the team (e.g. editing only the team's departments)."""
        db = self.db
        existing_by_user = {m.user_id: m for m in t.members}
        keep: list[IntakeTeamMember] = []
        seen: set[str] = set()
        if sum(1 for m in members if m.is_lead) > 1:
            raise HTTPException(422, "A team can have only one lead")
        if any(m.is_lead is not None for m in members):
            # Clear the old lead first: the partial unique index is checked row by row.
            for row in t.members:
                row.is_lead = False
            db.flush()
        for m in members:
            if m.user_id in seen:
                continue
            seen.add(m.user_id)
            u = db.get(User, m.user_id)
            if u is None or u.org_id != org_id:
                raise HTTPException(404, "Team member not found in org")
            capacity = max(0, m.capacity)
            row = existing_by_user.get(m.user_id)
            if row is not None:
                row.capacity = capacity
                row.active = m.active
                if m.is_lead is not None:
                    row.is_lead = m.is_lead
            else:
                row = IntakeTeamMember(org_id=org_id, user_id=m.user_id, capacity=capacity,
                                       active=m.active, is_lead=bool(m.is_lead))
            keep.append(row)
        t.members = keep

    def create_team(self, *, actor: User, payload) -> dict:
        db = self.db
        key = (payload.key or "").strip().lower()
        if not _KEY_RE.match(key):
            raise HTTPException(422, "Team key must be lowercase alphanumeric / dash / underscore")
        if db.scalar(select(IntakeTeam.id).where(IntakeTeam.org_id == actor.org_id, IntakeTeam.key == key)):
            raise HTTPException(409, f'A team "{key}" already exists')
        if payload.overflow_team_id:
            self._get_team(actor.org_id, payload.overflow_team_id)
            self._check_no_cycle(org_id=actor.org_id, team_id=None, overflow_id=payload.overflow_team_id)
        t = IntakeTeam(
            org_id=actor.org_id, key=key, name=payload.name.strip(),
            description=(payload.description or None), strategy=payload.strategy,
            overflow_team_id=payload.overflow_team_id, sort_order=payload.sort_order,
            expertise=(payload.expertise or None), departments=(payload.departments or None),
            created_by_user_id=actor.id, updated_by_user_id=actor.id,
        )
        self._apply_members(t, actor.org_id, payload.members)
        db.add(t)
        db.flush()
        if payload.is_default_intake:
            self._make_default_intake(t)
        write_audit_log(db, action="intake.team.created", resource_type="intake_team",
                        resource_id=t.id, org_id=actor.org_id, actor_user_id=actor.id,
                        after={"key": t.key, "name": t.name})
        db.commit()
        db.refresh(t)
        return self.serialize_team(t)

    def update_team(self, *, actor: User, team_id: str, payload) -> dict:
        db = self.db
        t = self._get_team(actor.org_id, team_id)
        if payload.overflow_team_id is not None and payload.overflow_team_id:
            self._get_team(actor.org_id, payload.overflow_team_id)
            self._check_no_cycle(org_id=actor.org_id, team_id=t.id, overflow_id=payload.overflow_team_id)
        for attr in ("name", "description", "active", "strategy", "sort_order", "overflow_team_id",
                     "expertise", "departments"):
            val = getattr(payload, attr, None)
            if val is not None:
                setattr(t, attr, val)
        if payload.members is not None:
            self._apply_members(t, actor.org_id, payload.members)
        if payload.is_default_intake:
            self._make_default_intake(t)
        t.updated_by_user_id = actor.id
        db.flush()
        write_audit_log(db, action="intake.team.updated", resource_type="intake_team",
                        resource_id=t.id, org_id=actor.org_id, actor_user_id=actor.id, after={"key": t.key})
        db.commit()
        db.refresh(t)
        return self.serialize_team(t)

    def _make_default_intake(self, t: IntakeTeam) -> None:
        """Exactly one default intake team per org."""
        db = self.db
        for other in db.scalars(select(IntakeTeam).where(IntakeTeam.org_id == t.org_id,
                                                         IntakeTeam.is_default_intake.is_(True))).all():
            other.is_default_intake = False
        t.is_default_intake = True

    def delete_team(self, *, actor: User, team_id: str) -> None:
        db = self.db
        t = self._get_team(actor.org_id, team_id)
        uses = self._uses(t)
        if uses:
            # A workflow step naming a deleted team would ask nobody.
            raise HTTPException(409, "This team is still used — " + "; ".join(u["where"] for u in uses[:5])
                                + ". Move those steps to another team first.")
        # NULL other pools' overflow pointers first (the model uses SET NULL, but
        # be explicit so the app state is clean immediately).
        for other in db.scalars(select(IntakeTeam).where(IntakeTeam.overflow_team_id == t.id)).all():
            other.overflow_team_id = None
        write_audit_log(db, action="intake.team.deleted", resource_type="intake_team",
                        resource_id=t.id, org_id=actor.org_id, actor_user_id=actor.id, before={"key": t.key})
        db.delete(t)  # members cascade
        db.commit()


# --- DI-MIGRATION: temporary wrappers ---------------------------------------
# Module-level names are still imported directly by app.workflows.service,
# app.intake.service, app.approvals, app.intake.seed and tests. Tracked in
# backend/DI_MIGRATION.md.

def _label(db: Session, uid: str | None) -> str | None:
    return TeamService(db)._label(uid)


def ensure_default_teams(db: Session, *, org_id: str, actor_user_id: str | None = None) -> list[IntakeTeam]:
    return TeamService(db).ensure_default_teams(org_id=org_id, actor_user_id=actor_user_id)


def team_lead_user_id(db: Session, *, team_id: str) -> str | None:
    return TeamService(db).team_lead_user_id(team_id=team_id)


def default_intake_team(db: Session, *, org_id: str) -> IntakeTeam | None:
    return TeamService(db).default_intake_team(org_id=org_id)


def member_users(db: Session, *, team_id: str | None, org_id: str) -> list[User]:
    return TeamService(db).member_users(team_id=team_id, org_id=org_id)


def pick_from_pool(db: Session, *, team_id: str, exclude_user_id: str | None = None) -> PoolPick | None:
    return TeamService(db).pick_from_pool(team_id=team_id, exclude_user_id=exclude_user_id)


def serialize_team(db: Session, t: IntakeTeam) -> dict:
    return TeamService(db).serialize_team(t)


def list_teams(db: Session, *, org_id: str) -> list[dict]:
    return TeamService(db).list_teams(org_id=org_id)


def _apply_members(db: Session, t: IntakeTeam, org_id: str, members: Sequence[TeamMemberSpec]) -> None:
    return TeamService(db)._apply_members(t, org_id, members)


def create_team(db: Session, *, actor: User, payload) -> dict:
    return TeamService(db).create_team(actor=actor, payload=payload)


def update_team(db: Session, *, actor: User, team_id: str, payload) -> dict:
    return TeamService(db).update_team(actor=actor, team_id=team_id, payload=payload)


def delete_team(db: Session, *, actor: User, team_id: str) -> None:
    return TeamService(db).delete_team(actor=actor, team_id=team_id)
