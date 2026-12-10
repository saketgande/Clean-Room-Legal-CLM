"""The two boards over case files (spec 018 A3.11): Confirmed cases and Active workflows.

Failure modes guarded: history mixed into the active list, counts that follow the tab they label,
a confirmation shown as "paper" for a case a person or Aegis confirmed, a downloaded order not
counted, a workflow card for a closed or decided case, "mine" missing the notices a person only
owns through a step, and a blocked case not saying why. Service level, one rolled-back transaction."""

from datetime import date, timedelta

from app.core.database import new_uuid, utcnow
from app.notices import boards
from app.notices import schemas as s
from app.notices.court.models import CourtCase, CourtCaseCandidate, CourtCaseOrder
from app.notices.models import NoticeDocument
from app.workflows import service as wf
from app.workflows.builtin import seed_builtin_flows
from tests import test_notice_actions as _base

env = _base.env


def _case(env, **kw):
    c = CourtCase(org_id=env.org, provider_case_id=new_uuid()[:16].upper(), is_official_cnr=False,
                  parties=[{"name": "Acme Ltd", "role": "petitioner"}, {"name": "Us Pvt", "role": "respondent"}],
                  **kw)
    env.db.add(c)
    env.db.flush()
    return c


def _cases(env, **kw):
    return boards.cases(env.db, env.admin, s.CaseListParams(**kw))


def test_cases_split_active_and_history_and_counts_ignore_the_state(env):
    """History must not leak into the active list, and each tab's count must stay put when the other is shown."""
    ent, _cat = env.entity_and_category()
    live = env.notice(legal_entity_id=ent.id)
    done = env.notice(legal_entity_id=ent.id, status="closed", closure_reason="decided")
    active = _cases(env, legal_entity_id=ent.id)
    history = _cases(env, legal_entity_id=ent.id, state="history")
    assert [i.id for i in active.items] == [live.id] and [i.id for i in history.items] == [done.id]
    assert active.counts.active == history.counts.active == 1 and active.counts.history == 1
    assert history.items[0].closure_reason == "decided" and history.items[0].workflow is None
    assert _cases(env, legal_entity_id=ent.id, raised_by="us").total == 0
    assert _cases(env, legal_entity_id=ent.id, page_size=1, page=2).items == []


def test_case_row_reads_court_case_confirmation_paper_and_orders(env):
    """Next hearing and status come from the court case only; a confirmed candidate decides the
    confirmation; an attached original is 'received'; a downloaded order is counted apart."""
    ent, _ = env.entity_and_category()
    case = _case(env, case_number="CS/9/2025", court_name="District Court", status="Pending",
                 next_hearing_date=date.today() + timedelta(days=9))
    n = env.with_file(legal_entity_id=ent.id)
    n.court_case_id, n.source, n.subject = case.id, "discovery", None
    doc = env.db.query(NoticeDocument).filter_by(notice_id=n.id).one()
    env.db.add_all([
        CourtCaseOrder(org_id=env.org, court_case_id=case.id, provider_order_ref="a", kind="interim",
                       storage_object_id=doc.storage_object_id),
        CourtCaseOrder(org_id=env.org, court_case_id=case.id, provider_order_ref="b", kind="interim")])
    env.db.add(CourtCaseCandidate(
        org_id=env.org, purpose="discovery", legal_entity_id=ent.id, provider_case_id=case.provider_case_id,
        status="confirmed", decided_by="auto", decided_by_user_id=None, decided_at=utcnow(),
        created_notice_id=n.id, score=0.96))
    env.db.flush()
    row = _cases(env, legal_entity_id=ent.id).items[0]
    assert row.title == "Acme Ltd v. Us Pvt" and row.case_number == "CS/9/2025"
    assert row.next_hearing_date == case.next_hearing_date and row.case_status == "Pending"
    assert (row.confirmation.by, row.confirmation.score) == ("auto", 0.96)
    assert (row.orders, row.orders_downloaded, row.paper.state) == (2, 1, "received")


def test_paper_only_case_is_confirmed_by_paper_and_awaiting_or_ours_sent(env):
    ent, _ = env.entity_and_category()
    them = env.notice(legal_entity_id=ent.id, subject="Theirs")
    ours = env.notice(legal_entity_id=ent.id, subject="Ours", direction="sent", raised_by="us",
                      notice_date=date(2026, 5, 1))
    rows = {r.id: r for r in _cases(env, legal_entity_id=ent.id).items}
    assert rows[them.id].confirmation.by == "paper" and rows[them.id].paper.state == "awaiting"
    assert rows[ours.id].paper.state == "ours_sent" and rows[ours.id].paper.date == date(2026, 5, 1)


# ---------------------------------------------------------------- workflows board


def _starter(env):
    seed_builtin_flows(env.db, org_id=env.org, actor_id=env.admin.id)
    return next(f for f in wf.list_flows(env.db, org_id=env.org) if f.name == "Notice — filed against us")


def _board(env, **kw):
    return boards.workflows(env.db, env.admin, s.WorkflowListParams(**kw))


def test_workflow_scopes_blocked_only_and_due_order(env):
    """Mine = owner or the person the step resolves to; team = my teams; all = every open case with a
    current step. A closed or decided case has no card. Blocked-only keeps only what cannot move."""
    _starter(env)
    other = env.person()
    mine_team = env.team([env.admin])
    other_team = env.team([other])
    late = utcnow() - timedelta(hours=5)
    blocked = env.notice(owner_user_id=env.admin.id, team_id=mine_team.id, ack_due_at=late)
    fine = env.notice(owner_user_id=env.admin.id, team_id=mine_team.id,
                      ack_due_at=utcnow() + timedelta(days=1))
    theirs = env.notice(owner_user_id=other.id, team_id=other_team.id)
    closed = env.notice(owner_user_id=env.admin.id, status="closed", closure_reason="decided")
    ids = {blocked.id, fine.id, theirs.id, closed.id}
    seen = lambda r: [i.notice_id for i in r.items if i.notice_id in ids]
    mine, team, everything = _board(env), _board(env, scope="team"), _board(env, scope="all")
    assert set(seen(mine)) == {blocked.id, fine.id} and set(seen(team)) == {blocked.id, fine.id}
    assert set(seen(everything)) == {blocked.id, fine.id, theirs.id}
    assert everything.counts.all >= 3 and mine.counts.mine >= 2 and mine.counts.team >= 2
    only = _board(env, scope="all", blocked_only=True)
    assert blocked.id in seen(only) and fine.id not in seen(only)
    row = next(i for i in everything.items if i.notice_id == blocked.id)
    assert row.step_name == "Acknowledge" and row.blocked.startswith("Not acknowledged in time")
    assert row.needed == "The owner confirms they have it." and row.action == "acknowledge"
    assert 1 <= row.step_index <= row.steps_total
    assert [i.notice_id for i in everything.items if i.notice_id in ids].index(blocked.id) < \
        [i.notice_id for i in everything.items if i.notice_id in ids].index(fine.id)  # earliest due first


def test_workflow_board_pages_in_python(env):
    _starter(env)
    for _ in range(2):
        env.notice(owner_user_id=env.admin.id)
    page = _board(env, page_size=1)
    assert len(page.items) == 1 and page.total >= 2


def test_boards_routes_exist_and_dashboard_reports_are_gone():
    from app.main import app

    paths = {r.path for r in app.routes}
    assert "/api/v1/notices/cases" in paths and "/api/v1/notices/workflows" in paths
    assert "/api/v1/notices/dashboard" not in paths and "/api/v1/notices/reports" not in paths
