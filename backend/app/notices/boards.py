"""The two boards over case files (spec 018 A3.11): Confirmed cases and Active workflows.

Read-only. Visibility is `access.visible_filter`; nothing here commits. The workflow board computes each
notice's tracker on read, so it is capped (see `WORKFLOW_SCAN_CAP`)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, case, exists, func, or_, select, true
from sqlalchemy.orm import Session

from app.auth.models import User
from app.intake.models import IntakeTeamMember
from app.notices import access, case_status, triggers
from app.notices import schemas as s
from app.notices import workflow as tracker
from app.notices.court import identify
from app.notices.court.models import CourtCase, CourtCaseCandidate, CourtCaseChange, CourtCaseOrder
from app.notices.court.provider_calls import court_mode
from app.notices.deadlines import NOT_REMINDED
from app.notices.models import Notice, NoticeDeadline, NoticeDocument, NoticeHearing
from app.parties.models import LegalEntity
from app.search.fts import like_contains

# ponytail: the tracker is computed per notice on read, so the board looks at the newest 500 open
# notices; store the current step on the notice if this gets slow.
WORKFLOW_SCAN_CAP = 500


def case_title(notice: Notice, case: CourtCase | None) -> str:
    """Subject, else the linked case's parties (identify.case_title), else the ref."""
    if notice.subject:
        return notice.subject
    if case is not None and case.parties:
        return identify.case_title(
            [p for p in case.parties if isinstance(p, dict)])
    return notice.ref


def _names(db: Session, model, ids: set, attr: str = "name") -> dict[str, s.NamedRef]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {r.id: s.NamedRef(id=r.id, name=getattr(r, attr))
            for r in db.scalars(select(model).where(model.id.in_(ids)))}


def _aware(d: date | datetime | None) -> datetime | None:
    if d is None:
        return None
    if isinstance(d, datetime):
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _filters(db: Session, user: User, legal_entity_id: str | None, raised_by: str | None) -> list:
    f = [access.visible_filter(db, user)]
    if legal_entity_id:
        f.append(Notice.legal_entity_id == legal_entity_id)
    if raised_by:
        f.append(Notice.raised_by == raised_by)
    return f


# ------------------------------------------------------------------ confirmed cases

UPDATE_KINDS = ("order", "status", "stage")
_RISK_RANK = {"high": 0, "medium": 1, "low": 2}


def _my_teams(db: Session, user: User) -> set[str]:
    return set(db.scalars(select(IntakeTeamMember.team_id).where(
        IntakeTeamMember.org_id == user.org_id, IntakeTeamMember.user_id == user.id,
        IntakeTeamMember.active.is_(True))))


def _unreviewed_update():
    return exists().where(
        CourtCaseChange.court_case_id == Notice.court_case_id, CourtCaseChange.alert_kind.in_(UPDATE_KINDS),
        CourtCaseChange.reviewed_at.is_(None))


def _count_where(db: Session, *conds) -> int:
    return db.scalar(select(func.count()).select_from(Notice)
                     .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id).where(*conds)) or 0


def _case_filters(db: Session, user: User, p: s.CaseListParams, today: date) -> list:
    """Every filter except `state`; the list and the counts both use this, so they agree."""
    f = _filters(db, user, p.legal_entity_id, p.raised_by)
    if p.court_status:
        f.append(case_status.status_expr(today) == p.court_status)
    if p.department:
        f.append(Notice.department.is_(None) if p.department == "none" else Notice.department == p.department)
    if p.risk:
        f.append(Notice.risk.is_(None) if p.risk == "none" else Notice.risk == p.risk)
    if p.court:
        pat = like_contains(p.court.strip())
        f.append(or_(Notice.court_name.ilike(pat, escape="\\"), CourtCase.court_name.ilike(pat, escape="\\")))
    if p.age:
        filed = case_status.filed_on_expr(known_only=True)

        def edge(years: int) -> date:
            return today - timedelta(days=365 * years)

        f.append({
            "lt1": filed > edge(1), "1to2": and_(filed <= edge(1), filed > edge(2)),
            "2to5": and_(filed <= edge(2), filed > edge(5)), "5plus": filed <= edge(5),
            "unknown": filed.is_(None)}[p.age])
    if p.mine:
        f.append(Notice.owner_user_id == user.id)
    if p.team:
        f.append(Notice.team_id.in_(_my_teams(db, user) or {""}))
    if p.waiting_on_me or p.blocked:
        entries = _scan(db, user)
        ids = {n.id for n, v, _ in entries
               if (not p.waiting_on_me or n.owner_user_id == user.id or user.id in v["now"]["who_ids"])
               and (not p.blocked or v["now"]["blocked"])}
        f.append(Notice.id.in_(ids or {""}))
    if p.no_owner:
        f.append(Notice.owner_user_id.is_(None))
    if p.no_counsel:
        f.append(or_(Notice.our_counsel.is_(None), Notice.our_counsel == ""))
    if p.outcome_missing:
        f.append(case_status.outcome_due_expr(today))
    if p.to_review:
        f.append(_unreviewed_update())
    if p.q and p.q.strip():
        pat = like_contains(p.q.strip())
        f.append(or_(*(c.ilike(pat, escape="\\") for c in (
            Notice.subject, Notice.ref, Notice.case_number, CourtCase.case_number, CourtCase.title))))
    return f


def _order(p: s.CaseListParams) -> list:
    sort, desc = p.sort, p.desc
    if p.state == "history" and "sort" not in p.model_fields_set:
        sort, desc = "decided", True  # a closed case is read by when it ended
    col = {
        "hearing": CourtCase.next_hearing_date, "last_move": case_status.last_move_expr(),
        "title": func.lower(func.coalesce(Notice.subject, CourtCase.title, Notice.ref)),
        "filed": case_status.filed_on_expr(), "decided": case_status.decided_on_expr(),
        "risk": case(_RISK_RANK, value=Notice.risk, else_=3)}[sort]
    return [col.desc().nulls_last() if desc else col.asc().nulls_last(), Notice.created_at.desc(), Notice.id]


def cases(db: Session, user: User, p: s.CaseListParams) -> s.CaseListResponse:
    today = case_status.local_today()
    f = _case_filters(db, user, p, today)
    start = case_status.period_start(p.period, today)
    ended = [case_status.decided_on_expr() >= start] if start else []
    active_c, history_c = Notice.status != "closed", and_(Notice.status == "closed", *ended)
    counts = s.CaseCounts(active=_count_where(db, *f, active_c), history=_count_where(db, *f, history_c))
    state = history_c if p.state == "history" else active_c
    total = counts.history if p.state == "history" else counts.active
    stale = case_status.court_data_stale_expr()
    outcomes_due = (select(func.count()).where(
        NoticeHearing.notice_id == Notice.id, NoticeHearing.hearing_date < today, NoticeHearing.outcome.is_(None),
        Notice.status != "closed").scalar_subquery())
    to_review = (select(func.count()).where(
        CourtCaseChange.court_case_id == Notice.court_case_id, CourtCaseChange.alert_kind.in_(UPDATE_KINDS),
        CourtCaseChange.reviewed_at.is_(None)).scalar_subquery())
    found = db.execute(
        select(Notice, CourtCase, case_status.status_expr(today), stale, case_status.last_move_expr(),
               case_status.decided_on_expr(), case_status.last_outcome_expr(), outcomes_due, to_review)
        .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id).where(*f, state).order_by(*_order(p))
        .offset((p.page - 1) * p.page_size).limit(p.page_size)).all()
    rows = [r[0] for r in found]
    extra = {r[0].id: r[2:] for r in found}
    ids = [n.id for n in rows]
    case_by = {r[1].id: r[1] for r in found if r[1] is not None}
    orders: dict[str, tuple[int, int]] = {}
    if case_by:
        for cid, n_all, n_file in db.execute(
                select(CourtCaseOrder.court_case_id, func.count(),
                       func.count(CourtCaseOrder.storage_object_id))
                .where(CourtCaseOrder.court_case_id.in_(list(case_by))).group_by(CourtCaseOrder.court_case_id)):
            orders[cid] = (n_all, n_file)
    cand = {}
    if ids:
        for c in db.scalars(select(CourtCaseCandidate).where(
                CourtCaseCandidate.org_id == user.org_id, CourtCaseCandidate.created_notice_id.in_(ids),
                CourtCaseCandidate.status == "confirmed").order_by(CourtCaseCandidate.decided_at)):
            cand[c.created_notice_id] = c
    originals = set(db.scalars(select(NoticeDocument.notice_id).where(
        NoticeDocument.notice_id.in_(ids or [""]), NoticeDocument.role == "original")))
    ents = _names(db, LegalEntity, {n.legal_entity_id for n in rows})
    people = _names(db, User, {n.created_by_user_id for n in rows} | {n.owner_user_id for n in rows}
                    | {c.decided_by_user_id for c in cand.values()}, "full_name")
    owners = people
    perms = access.viewer_permissions(db, user)
    items = []
    for n in rows:
        case = case_by.get(n.court_case_id)
        c = cand.get(n.id)
        if c is not None:
            by = c.decided_by or ("person" if c.decided_by_user_id else "auto")
            conf = s.CaseConfirmation(by=by, person=people.get(c.decided_by_user_id),
                                      score=float(c.score) if c.score is not None else None,
                                      at=c.decided_at or n.created_at)
        elif n.source == "discovery":
            conf = s.CaseConfirmation(by="person", person=None, score=None, at=n.created_at)
        else:
            conf = s.CaseConfirmation(by="paper", person=people.get(n.created_by_user_id), score=None,
                                      at=n.created_at)
        wf = None
        if n.status != "closed":
            v = tracker.view(db, user, n, perms=perms, allowed=set())
            if v["steps"]:
                idx = next((i for i, r in enumerate(v["steps"]) if v["now"] and r["id"] == v["now"]["step_id"]),
                           None)
                row = v["steps"][idx] if idx is not None else None
                wf = s.CaseWorkflowSummary(
                    step_name=row["name"] if row else None, step_index=idx + 1 if row else None,
                    steps_total=len(v["steps"]), who=row["who"] if row else None,
                    blocked=v["now"]["blocked"] if v["now"] else None)
        if n.id in originals:
            paper = s.CasePaper(state="received", date=n.received_on)
        elif n.direction == "sent":
            paper = s.CasePaper(state="ours_sent", date=n.notice_date)
        elif n.raised_by == "them":
            paper = s.CasePaper(state="awaiting", date=None)
        else:
            paper = s.CasePaper(state="none", date=None)
        n_orders = orders.get(n.court_case_id, (0, 0))
        c_status, c_stale, moved, decided_on, last_outcome, n_due, n_review = extra[n.id]
        items.append(s.CaseRow(
            id=n.id, ref=n.ref, title=case_title(n, case), source=n.source, raised_by=n.raised_by,
            legal_entity=ents.get(n.legal_entity_id),
            case_number=(case.case_number if case and case.case_number else n.case_number),
            court_name=(case.court_name if case and case.court_name else n.court_name),
            next_hearing_date=case.next_hearing_date if case else None,
            case_status=case.status if case else None, confirmation=conf, workflow=wf, paper=paper,
            orders=n_orders[0], orders_downloaded=n_orders[1], status=n.status,
            closure_reason=n.closure_reason, court_status=c_status, court_data_stale=bool(c_stale),
            stage=case.stage if case else None, last_move=moved, decided_on=decided_on,
            department=n.department, risk=n.risk, our_counsel=n.our_counsel, owner=owners.get(n.owner_user_id),
            last_outcome=last_outcome, outcomes_due=n_due or 0, to_review=n_review or 0))
    return s.CaseListResponse(items=items, total=total, page=p.page, page_size=p.page_size, counts=counts)


# ------------------------------------------------------------------ active workflows


def _scan(db: Session, user: User) -> list[tuple[Notice, dict, dict]]:
    """(notice, tracker view, current step row) for the newest open notices that have a step now."""
    perms = access.viewer_permissions(db, user)
    notices = list(db.scalars(
        select(Notice).where(access.visible_filter(db, user), Notice.status != "closed")
        .order_by(Notice.created_at.desc(), Notice.id).limit(WORKFLOW_SCAN_CAP)))
    entries = []
    for n in notices:
        v = tracker.view(db, user, n, perms=perms, allowed=set())
        if v["now"] is None:
            continue
        entries.append((n, v, next(r for r in v["steps"] if r["id"] == v["now"]["step_id"])))
    return entries


def workflows(db: Session, user: User, p: s.WorkflowListParams) -> s.WorkflowListResponse:
    entries = [e for e in _scan(db, user) if not (p.blocked_only and not e[1]["now"]["blocked"])]
    notices = [e[0] for e in entries]
    my_teams = _my_teams(db, user)
    cases_by = {c.id: c for c in db.scalars(select(CourtCase).where(
        CourtCase.id.in_({n.court_case_id for n in notices if n.court_case_id} or {""})))}
    ents = _names(db, LegalEntity, {n.legal_entity_id for n in notices})

    def mine(n: Notice, v: dict) -> bool:
        return n.owner_user_id == user.id or user.id in v["now"]["who_ids"]

    counts = s.WorkflowCounts(mine=sum(1 for n, v, _ in entries if mine(n, v)),
                              team=sum(1 for n, _, _ in entries if n.team_id in my_teams), all=len(entries))
    keep = {"mine": lambda n, v: mine(n, v), "team": lambda n, v: n.team_id in my_teams,
            "all": lambda n, v: True}[p.scope]
    kept = [e for e in entries if keep(e[0], e[1])]

    def order(e):
        n, _, row = e
        case = cases_by.get(n.court_case_id)
        when = row["due_at"] or _aware(case.next_hearing_date if case else None)
        return (when is None, when or datetime.max.replace(tzinfo=UTC))

    kept.sort(key=order)
    page = kept[(p.page - 1) * p.page_size: p.page * p.page_size]
    items = []
    for n, v, row in page:
        case = cases_by.get(n.court_case_id)
        now = v["now"]
        items.append(s.WorkflowRow(
            notice_id=n.id, ref=n.ref, title=case_title(n, case), raised_by=n.raised_by,
            legal_entity=ents.get(n.legal_entity_id),
            court_name=(case.court_name if case and case.court_name else n.court_name),
            next_hearing_date=case.next_hearing_date if case else None, workflow_name=v["workflow_name"],
            step_name=row["name"], step_index=[r["id"] for r in v["steps"]].index(row["id"]) + 1,
            steps_total=len(v["steps"]), action=now["action"], who=row["who"], needed=now["needed"],
            blocked=now["blocked"], due_at=row["due_at"]))
    return s.WorkflowListResponse(items=items, total=len(kept), page=p.page, page_size=p.page_size,
                                  counts=counts)


# ------------------------------------------------------------------ my week (A5.8)

DIARY_DAYS = 13  # today .. today + 13
DIARY_MAX, OUTCOMES_MAX, RECENT_MAX, RECENT_DAYS = 200, 100, 50, 14
# ponytail: each diary source is read in full for its window (a fortnight plus overdue deadlines) and
# cut to DIARY_MAX in Python; push the cut into SQL if a scope ever carries thousands of overdue items.


def _scope_filter(db: Session, user: User, scope: str):
    if scope == "mine":
        return Notice.owner_user_id == user.id
    if scope == "team":
        return Notice.team_id.in_(_my_teams(db, user) or {""})
    if access.READ not in access.viewer_permissions(db, user):
        raise HTTPException(403, "You do not have access to every case.")
    return true()


def _record_hearing(case: CourtCase | None, day: date) -> dict:
    for h in ((case.record or {}).get("hearings") or []) if case else []:
        if isinstance(h, dict) and h.get("hearing_date") == day.isoformat():
            return h
    return {}


def _facts(db: Session, today: date, ids: set[str]) -> dict[str, tuple]:
    """(court_status, data stale, last outcome) per notice, from the same expressions as the list."""
    if not ids:
        return {}
    return {r[0]: r[1:] for r in db.execute(
        select(Notice.id, case_status.status_expr(today), case_status.court_data_stale_expr(),
               case_status.last_outcome_expr())
        .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id).where(Notice.id.in_(ids)))}


ACTIONS_MAX = 100


def _actions(db: Session, user: User, scope: str) -> tuple[list[s.ActionItem], int]:
    """The current task / decision / approval of every open run (the opened one too) that is mine, or my
    team's, by due date. Same scan cap as the workflows board."""
    perms = access.viewer_permissions(db, user)
    notices = list(db.scalars(
        select(Notice).where(access.visible_filter(db, user), Notice.status != "closed")
        .order_by(Notice.created_at.desc(), Notice.id).limit(WORKFLOW_SCAN_CAP)))
    my_teams = _my_teams(db, user)
    runs = triggers.open_runs(db, [n.id for n in notices])
    cases_by = {c.id: c for c in db.scalars(select(CourtCase).where(
        CourtCase.id.in_({n.court_case_id for n in notices if n.court_case_id} or {""})))}
    now, items = datetime.now(UTC), []
    for n in notices:
        views = [(None, "opened", tracker.view(db, user, n, perms=perms, allowed=set()))]
        views += [(r.id, r.trigger, tracker.view(db, user, n, perms=perms, allowed=set(), run=r))
                  for r in runs.get(n.id, [])]
        for run_id, trigger, v in views:
            cur = v["now"]
            if cur is None or cur["action"] not in ("complete_step", "approve_step"):
                continue
            mine = n.owner_user_id == user.id or user.id in cur["who_ids"]
            if not (scope == "all" or (scope == "mine" and mine) or (scope == "team" and (
                    mine or n.team_id in my_teams))):
                continue
            row = next(r for r in v["steps"] if r["id"] == cur["step_id"])
            items.append(s.ActionItem(
                notice_id=n.id, title=case_title(n, cases_by.get(n.court_case_id)), run_id=run_id,
                step_id=row["id"], step_name=row["name"],
                kind="approval" if row["kind"] == "approval" else "decision" if row["options"] else "task",
                due_at=row["due_at"], overdue=bool(row["due_at"] and row["due_at"] < now), trigger=trigger,
                can_act=cur["can_act"]))
    items.sort(key=lambda a: (a.due_at is None, a.due_at or datetime.max.replace(tzinfo=UTC), a.title))
    return items[:ACTIONS_MAX], len(items)


def week(db: Session, user: User, p: s.WeekParams) -> s.NoticeWeek:
    today = case_status.local_today()
    vis = and_(access.visible_filter(db, user), _scope_filter(db, user, p.scope))
    perms = access.viewer_permissions(db, user)

    def can_record(n: Notice) -> bool:
        return access.can_act(perms, user, n)

    # --- diary: hearings from the one hearing source, other live deadlines, overdue deadlines first
    window_end = today + timedelta(days=DIARY_DAYS)
    items: list[tuple] = [(h.on, h.notice_id, h.hearing_id, h.purpose, h.label, "hearing")
                          for h in case_status.upcoming_hearings(db, vis, today, window_end)]
    live = [Notice.status.not_in(NOT_REMINDED), NoticeDeadline.superseded_at.is_(None),
            NoticeDeadline.cancelled_at.is_(None), vis,
            # a hearing deadline on a court case is covered by its hearing rows
            or_(NoticeDeadline.kind != "hearing", Notice.court_case_id.is_(None))]
    for d, in db.execute(select(NoticeDeadline).join(Notice, Notice.id == NoticeDeadline.notice_id)
                         .where(*live, NoticeDeadline.due_date <= window_end)):
        items.append((d.due_date, d.notice_id, None, None, d.title or d.source_label,
                      "hearing" if d.kind == "hearing" else "deadline"))
    # a past hearing deadline of a case with no court record is overdue; a hearing row is "outcome to record"
    items.sort(key=lambda i: (i[0], i[1]))
    diary_total = len(items)
    items = items[:DIARY_MAX]
    nids = {i[1] for i in items}
    notice_by = {n.id: n for n in db.scalars(select(Notice).where(Notice.id.in_(nids or {""})))}
    case_by = {c.id: c for c in db.scalars(select(CourtCase).where(
        CourtCase.id.in_({n.court_case_id for n in notice_by.values() if n.court_case_id} or {""})))}
    facts = _facts(db, today, nids)
    people = _names(db, User, {n.owner_user_id for n in notice_by.values()}, "full_name")
    diary = []
    for day, nid, hid, purpose, label, kind in items:
        n = notice_by[nid]
        c = case_by.get(n.court_case_id)
        st, stale, last = facts[nid]
        diary.append(s.DiaryItem(
            notice_id=nid, title=case_title(n, c), date=day, kind=kind, hearing_id=hid,
            deadline_label=label if hid is None else None, overdue=day < today,
            court_name=(c.court_name if c and c.court_name else n.court_name),
            case_number=(c.case_number if c and c.case_number else n.case_number),
            stage=c.stage if c else None, purpose=purpose, owner=people.get(n.owner_user_id), risk=n.risk,
            department=n.department, last_outcome=last, court_status=st, court_data_stale=bool(stale),
            raised_by=n.raised_by, our_counsel=n.our_counsel))
    diary.sort(key=lambda d: (d.date, d.title))

    # --- outcomes to record
    due_q = (select(NoticeHearing, Notice).join(Notice, Notice.id == NoticeHearing.notice_id)
             .where(vis, Notice.status != "closed", NoticeHearing.hearing_date < today,
                    NoticeHearing.outcome.is_(None)))
    due_total = db.scalar(select(func.count()).select_from(due_q.subquery())) or 0
    due_rows = db.execute(due_q.order_by(NoticeHearing.hearing_date, Notice.ref).limit(OUTCOMES_MAX)).all()
    cases_by = {c.id: c for c in db.scalars(select(CourtCase).where(
        CourtCase.id.in_({n.court_case_id for _, n in due_rows if n.court_case_id} or {""})))}
    owners = _names(db, User, {n.owner_user_id for _, n in due_rows}, "full_name")
    outcomes_due = []
    for h, n in due_rows:
        c = cases_by.get(n.court_case_id)
        nxt = c.next_hearing_date if c and c.next_hearing_date and c.next_hearing_date > h.hearing_date else None
        rec = _record_hearing(c, h.hearing_date)
        outcomes_due.append(s.OutcomeDue(
            notice_id=n.id, hearing_id=h.id, title=case_title(n, c), hearing_date=h.hearing_date,
            court_name=(c.court_name if c and c.court_name else n.court_name), purpose=h.purpose,
            owner=owners.get(n.owner_user_id), suggested_next_date=nxt,
            court_business=rec.get("business") or rec.get("purpose"), can_record=can_record(n)))

    # --- recent rulings and court changes: change rows, then what was already on file on day one
    since = datetime.now(UTC) - timedelta(days=RECENT_DAYS)
    since_day = today - timedelta(days=RECENT_DAYS)
    recent: list[s.CourtUpdate] = []
    chg = db.execute(
        select(CourtCaseChange, Notice).join(Notice, Notice.court_case_id == CourtCaseChange.court_case_id)
        .where(vis, CourtCaseChange.alert_kind.in_(UPDATE_KINDS), CourtCaseChange.fetched_at >= since)
        .order_by(CourtCaseChange.fetched_at.desc()).limit(RECENT_MAX * 2)).all()
    orders = db.execute(
        select(CourtCaseOrder, Notice).join(Notice, Notice.court_case_id == CourtCaseOrder.court_case_id)
        .where(vis, CourtCaseOrder.baseline.is_(True), CourtCaseOrder.order_date >= since_day,
               CourtCaseOrder.order_date <= today).limit(RECENT_MAX * 2)).all()
    decided = db.execute(
        select(CourtCase, Notice).join(Notice, Notice.court_case_id == CourtCase.id)
        .where(vis, Notice.status != "closed", CourtCase.decision_date >= since_day,
               CourtCase.decision_date <= today).limit(RECENT_MAX * 2)).all()
    reviewers = _names(db, User, {c.reviewed_by_user_id for c, _ in chg}, "full_name")
    case_of = {c.id: c for c in db.scalars(select(CourtCase).where(CourtCase.id.in_(
        {n.court_case_id for _, n in [*chg, *orders]} or {""})))}
    for ch, n in chg:
        recent.append(s.CourtUpdate(
            id=ch.id, notice_id=n.id, title=case_title(n, case_of.get(n.court_case_id)), kind=ch.alert_kind,
            field=ch.field, old_value=ch.old_value, new_value=ch.new_value, at=_aware(ch.fetched_at),
            source="change", can_review=ch.reviewed_at is None and can_record(n), reviewed_at=ch.reviewed_at,
            reviewed_by=reviewers.get(ch.reviewed_by_user_id), review_note=ch.review_note))
    for o, n in orders:
        recent.append(s.CourtUpdate(
            id=o.id, notice_id=n.id, title=case_title(n, case_of.get(n.court_case_id)), kind="order",
            field="order", old_value=None, new_value=o.description or o.provider_order_ref,
            at=_aware(o.order_date), source="record", can_review=False, reviewed_at=None, reviewed_by=None,
            review_note=None))
    for c, n in decided:
        recent.append(s.CourtUpdate(
            id=f"{c.id}:decided:{n.id}", notice_id=n.id, title=case_title(n, c), kind="decided",
            field="decision_date", old_value=None, new_value=c.decision_date.isoformat(),
            at=_aware(c.decision_date), source="record", can_review=False, reviewed_at=None, reviewed_by=None,
            review_note=None))
    recent.sort(key=lambda u: u.at, reverse=True)

    actions, actions_total = _actions(db, user, p.scope)
    return s.NoticeWeek(
        today=today, scope=p.scope, period=p.period, diary=diary, diary_total=diary_total,
        actions=actions, actions_total=actions_total,
        outcomes_due=outcomes_due, outcomes_due_total=due_total, recent=recent[:RECENT_MAX],
        recent_total=len(recent), metrics=_metrics(db, vis, today, p.period), court_data=_court_data(db, vis))


def _metrics(db: Session, vis, today: date, period: str) -> s.WeekMetrics:
    base = select(Notice).outerjoin(CourtCase, CourtCase.id == Notice.court_case_id)
    start = case_status.period_start(period, today)
    decided_on, is_open = case_status.decided_on_expr(), Notice.status != "closed"

    def n(*conds) -> int:
        return db.scalar(select(func.count()).select_from(base.where(vis, *conds).subquery())) or 0

    def in_period(col) -> list:
        return [col >= start] if start else []

    status = dict.fromkeys(("hearing_scheduled", "awaiting_update", "no_date", "stale", "decided_to_close",
                            "pre_court", "closed"), 0)
    st = case_status.status_expr(today)
    for key, c in db.execute(select(st, func.count()).select_from(Notice)
                             .outerjoin(CourtCase, CourtCase.id == Notice.court_case_id)
                             .where(vis, is_open).group_by(st)):
        status[key] = c
    status["closed"] = n(Notice.status == "closed", decided_on.is_not(None), *in_period(decided_on))

    def grouped(col, labels: dict[str, str] | None = None) -> list[s.CountRow]:
        out = [s.CountRow(key=k, label=(labels or {}).get(k, k) if k else "Not set", count=c)
               for k, c in db.execute(select(col, func.count()).select_from(Notice).where(vis, is_open)
                                      .group_by(col).order_by(func.count().desc()))]
        return sorted(out, key=lambda r: (r.key is None, -r.count, r.label))

    rulings = db.scalar(select(func.count()).select_from(NoticeHearing).join(
        Notice, Notice.id == NoticeHearing.notice_id).where(
        vis, NoticeHearing.result.is_not(None), *in_period(NoticeHearing.hearing_date))) or 0
    return s.WeekMetrics(
        status=status, department=grouped(Notice.department), risk=grouped(Notice.risk),
        side={"us": 0, "them": 0} | dict(db.execute(
            select(Notice.raised_by, func.count()).select_from(Notice).where(vis, is_open)
            .group_by(Notice.raised_by)).all()),
        period={"new": n(*in_period(case_status.filed_on_expr())),
                "heard": n(CourtCase.last_hearing_date.is_not(None), *in_period(CourtCase.last_hearing_date)),
                "rulings": rulings, "decided": n(decided_on.is_not(None), *in_period(decided_on))})


def _court_data(db: Session, vis) -> s.CourtData:
    last, stale = db.execute(
        select(func.max(CourtCase.last_success_at),
               func.count(func.distinct(CourtCase.id)).filter(case_status.court_data_stale_expr()))
        .select_from(CourtCase).join(Notice, Notice.court_case_id == CourtCase.id)
        .where(vis, Notice.status != "closed")).one()
    return s.CourtData(sync_on=court_mode() != "off", last_checked_at=last, stale_cases=stale or 0)


# ------------------------------------------------------------------ fix list (A5.8)


def fix_list(db: Session, user: User) -> s.FixList:
    access.require_queue_access(db, user)
    today = case_status.local_today()
    vis = access.visible_filter(db, user)
    open_ = Notice.status != "closed"

    def n(*conds) -> int:
        return _count_where(db, vis, open_, *conds)

    no_file = exists().where(CourtCaseOrder.court_case_id == Notice.court_case_id,
                             CourtCaseOrder.storage_object_id.is_(None))
    found = db.scalar(select(func.count()).select_from(CourtCaseCandidate).where(
        CourtCaseCandidate.org_id == user.org_id, CourtCaseCandidate.purpose == "discovery",
        CourtCaseCandidate.status == "pending", CourtCaseCandidate.identification == "needs_review")) or 0
    counts = {
        "outcome_missing": n(case_status.outcome_due_expr(today)), "no_owner": n(Notice.owner_user_id.is_(None)),
        "no_department": n(Notice.department.is_(None)), "no_risk": n(Notice.risk.is_(None)),
        "no_counsel": n(or_(Notice.our_counsel.is_(None), Notice.our_counsel == "")),
        "orders_not_downloaded": n(no_file), "court_stale": n(case_status.court_data_stale_expr()),
        "found_to_review": found}
    return s.FixList(sections=[s.FixSection(key=k, count=c) for k, c in counts.items()])
