"""Who owns a notice: the most specific matching rule picks the team, the team's
rotation picks the person, and the lead / default team / admins catch what is left.
No commit here; the caller owns the transaction.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from app.core.database import utcnow
from app.notices import alerts, history
from app.notices.court.models import CourtCase
from app.notices.models import PRIORITIES, ROUTED_VIA, Notice, NoticeRoutingRule

OPEN_NOTICE = ("open", "acknowledged", "escalated")


def _urgency(notice: Notice) -> str | None:
    v = ((notice.reading or {}).get("urgency") or {}).get("value")
    return v if v in PRIORITIES else None


def select_rule(rules: list[NoticeRoutingRule], notice: Notice, *, court_level: str | None = None,
                ) -> NoticeRoutingRule | None:
    """Active rules whose every set condition equals the notice's value; most conditions
    wins, then sort_order, then oldest. `cond_priority` reads the notice's priority, else
    the AI urgency. `court_level` is the linked case's level, used when the notice has none
    (a case file opened from the court record carries no paper columns)."""
    have = {
        "cond_category_id": notice.category_id, "cond_legal_entity_id": notice.legal_entity_id,
        "cond_court_level": notice.court_level or court_level, "cond_priority": notice.priority or _urgency(notice),
    }
    fits = []
    for r in rules:
        set_conds = [(f, getattr(r, f)) for f in have if getattr(r, f) is not None]
        if r.active and all(have[f] == v for f, v in set_conds):
            fits.append((-len(set_conds), r.sort_order, r.created_at or utcnow(), r))
    return min(fits, key=lambda t: t[:3])[3] if fits else None


def assign_owner(
    db, notice: Notice, *, owner_user_id: str | None, team_id: str | None, via: str,
    actor_user_id: str | None, reason: str | None = None,
) -> None:
    """Set owner and team, restart the acknowledgement clock, tell the new owner, record it.
    `via` outside the routed_via values (e.g. "manual") leaves routed_via alone."""
    before = {"owner_user_id": notice.owner_user_id, "team_id": notice.team_id}
    had_owner = notice.owner_user_id is not None
    now = utcnow()
    notice.owner_user_id, notice.team_id = owner_user_id, team_id
    if via in ROUTED_VIA:
        notice.routed_via, notice.routed_at = via, now
    notice.acknowledged_at = notice.acknowledged_by_user_id = notice.acknowledged_channel = None
    notice.ack_reminded_at = notice.ack_escalated_at = None
    limit = notice.ack_limit_minutes or alerts.DEFAULT_ACK_LIMIT_MINUTES
    notice.ack_due_at = now + timedelta(minutes=limit) if owner_user_id else None
    verb = "reassigned" if had_owner else "assigned"
    history.record(
        db, notice, action=f"notice.{verb}", kind=verb, actor_user_id=actor_user_id,
        body=f"Owner set ({via})" + (f": {reason}" if reason else "."),
        before=before, after={"owner_user_id": owner_user_id, "team_id": team_id},
        data={"from": before["owner_user_id"], "to": owner_user_id, "via": via},
    )
    if owner_user_id:
        alerts.alert(db, org_id=notice.org_id, user_id=owner_user_id, notice=notice,
                     event_type="notice.assigned", subject=f"Notice {notice.ref} is assigned to you",
                     due=None, key={"assigned_at": now.isoformat()})


def route_notice(db, notice: Notice, *, actor_user_id: str | None) -> None:
    from app.intake.teams import TeamService

    svc = TeamService(db)
    rules = list(db.scalars(select(NoticeRoutingRule).where(
        NoticeRoutingRule.org_id == notice.org_id, NoticeRoutingRule.active.is_(True))).all())
    case = db.get(CourtCase, notice.court_case_id) if notice.court_case_id else None
    rule = select_rule(rules, notice, court_level=case.court_level if case else None)
    default = svc.default_intake_team(org_id=notice.org_id)
    # (team, via-for-rotation, via-for-lead): the rule's team first, then the default team.
    stages = []
    if rule is not None:
        stages.append((rule.team_id, "rotation", "team_lead"))
    if default is not None and (rule is None or default.id != rule.team_id):
        stages.append((default.id, "default_team", "default_team_lead"))
    exclude = notice.created_by_user_id if notice.direction == "sent" else None
    load = dict(db.execute(
        select(Notice.owner_user_id, func.count()).where(
            Notice.org_id == notice.org_id, Notice.status.in_(OPEN_NOTICE), Notice.deleted_at.is_(None),
            Notice.owner_user_id.is_not(None), Notice.id != notice.id,
        ).group_by(Notice.owner_user_id)).all())

    owner = team_id = via = None
    for tid, v_rot, v_lead in stages:
        pick = svc.pick_from_pool(team_id=tid, exclude_user_id=exclude, strategy="round_robin",
                                  extra_load=load, active_users_only=True)
        if pick is not None:
            owner, team_id, via = pick.user_id, pick.team_id, v_rot
            break
        lead = svc.team_lead_user_id(team_id=tid)
        if lead and lead != exclude:
            owner, team_id, via = lead, tid, v_lead
            break
    if rule is not None:
        notice.routing_rule_id = rule.id
        if notice.priority_set_by != "person":
            notice.priority, notice.priority_set_by = rule.priority, "rule"
    notice.ack_limit_minutes = rule.ack_limit_minutes if rule else alerts.DEFAULT_ACK_LIMIT_MINUTES
    if owner is None:
        notice.team_id = stages[0][0] if stages else None
        notice.routed_via, notice.routed_at = "none", utcnow()
        history.record(db, notice, action="notice.routed", kind="routed", actor_user_id=actor_user_id,
                       body="No one could be assigned; admins were told.",
                       data={"via": "none", "rule_id": rule.id if rule else None})
        alerts.alert_admins(db, org_id=notice.org_id, event_type="notice.unrouted",
                            subject=f"Notice {notice.ref} has no owner",
                            body=alerts._body(notice, None), key={"notice_id": notice.id, "stage": "unrouted"})
        return
    history.record(db, notice, action="notice.routed", kind="routed", actor_user_id=actor_user_id,
                   body=f"Routed ({via})" + (f" by rule {rule.name}." if rule else " to the default team."),
                   data={"via": via, "rule_id": rule.id if rule else None, "team_id": team_id})
    assign_owner(db, notice, owner_user_id=owner, team_id=team_id, via=via, actor_user_id=actor_user_id)
