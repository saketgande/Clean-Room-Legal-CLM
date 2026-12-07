"""Case basics on a case file: department, risk, counsel, business contact (spec 018 A5.4, A5.10).

Failure modes guarded: a detail that still answers the placeholder status, a department typed outside the
intake list, a business contact from nobody's organisation, a stranger editing, an edit with no audit row, the
agent's department overwriting one a person chose, and Ask Aegis recomputing (or dropping) the case state.
Service level, one rolled-back transaction."""

from datetime import timedelta
from types import SimpleNamespace

from app.core.database import new_uuid
from app.notices import case_status, departments
from app.notices import schemas as s
from app.notices.court import identification, identify
from app.notices.court.models import CourtCase
from app.notices.models import NoticeHearing
from tests import test_notice_actions as _base
from tests.test_notice_actions import _audited, _kinds
from tests.test_notice_workflow import _raises

env = _base.env
TODAY = case_status.local_today()


def _case(env, **kw):
    c = CourtCase(org_id=env.org, provider_case_id=new_uuid()[:16].upper(), is_official_cnr=False, **kw)
    env.db.add(c)
    env.db.flush()
    return c


def test_detail_carries_the_real_case_facts(env):
    """A detail built with the placeholder defaults would call every case 'closed' with no hearing."""
    c = _case(env, next_hearing_date=TODAY + timedelta(days=5), advocates=["A. Rao", "A. Rao", "B. Sen"],
              sync_state="stale")
    n = env.notice(owner_user_id=env.admin.id, court_case_id=c.id, risk="high", our_counsel="Rao & Co",
                   business_contact_user_id=env.admin.id)
    env.db.add_all([NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=TODAY + timedelta(days=5),
                                  source="court"),
                    NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=TODAY - timedelta(days=2),
                                  source="court")])
    env.db.flush()
    d = env.svc.get_detail(env.admin, n.id)
    assert d.court_status == "hearing_scheduled" and d.court_data_stale is True
    assert d.risk == "high" and d.our_counsel == "Rao & Co" and d.business_contact.id == env.admin.id
    assert d.counsel_suggestions == ["A. Rao", "B. Sen"]
    assert d.next_hearing.hearing_date == TODAY + timedelta(days=5) and d.outcomes_due == 1
    assert {"record_outcome", "add_hearing"} <= set(d.allowed_actions)


def test_detail_of_a_notice_with_no_court_case_is_pre_court(env):
    """A paper notice has no case: the facts must be empty, not an error."""
    d = env.svc.get_detail(env.admin, env.notice(owner_user_id=env.admin.id).id)
    assert d.court_status == "pre_court" and d.court_updates == [] and d.to_review == 0
    assert "review_updates" not in d.allowed_actions and "record_outcome" not in d.allowed_actions


def test_patch_sets_the_four_fields_and_audits(env):
    """A silent edit would leave no trail of who set the risk or the department."""
    n = env.notice(owner_user_id=env.admin.id)
    dept = departments.department_options()[0]
    d = env.svc.patch(env.admin, n.id, s.NoticePatch(
        department=dept, risk="medium", our_counsel="  Rao & Co ", business_contact_user_id=env.admin.id))
    assert (d.department, d.department_source, d.risk, d.our_counsel) == (dept, "user", "medium", "Rao & Co")
    assert d.business_contact.id == env.admin.id
    assert _audited(env, n, "notice.department_set") == 1 and _audited(env, n, "notice.edited") == 1
    assert "department_set" in _kinds(env, n)
    d = env.svc.patch(env.admin, n.id, s.NoticePatch(department=None, risk=None))
    assert d.department is None and d.department_source is None and d.risk is None


def test_patch_refuses_a_department_outside_the_list_and_a_foreign_user(env):
    """Free text would split the department counts; a foreign user id would leak across organisations."""
    n = env.notice(owner_user_id=env.admin.id)
    _raises(422, env.svc.patch, env.admin, n.id, s.NoticePatch(department="Underwater Basket Weaving"))
    _raises(422, env.svc.patch, env.admin, n.id, s.NoticePatch(business_contact_user_id=new_uuid()))
    assert n.department is None and n.business_contact_user_id is None


def test_patch_needs_edit_rights(env):
    """Edit follows allowed_actions: a person who is neither owner nor legal team gets 403."""
    n = env.notice(owner_user_id=env.person().id)
    env.perms["value"] = {"notice:assigned", "notice:read"}
    _raises(403, env.svc.patch, env.admin, n.id, s.NoticePatch(risk="low"))
    assert n.risk is None


def test_ai_department_never_overwrites_a_persons_choice(env):
    """The agent re-running on a case a person already filed must not undo their department."""
    depts = departments.department_options()
    n = env.notice(owner_user_id=env.admin.id)
    identification._set_category(env.db, n, (None, "why", "c1", depts[0]), None)
    assert (n.department, n.department_source) == (depts[0], "ai")
    assert "department_suggested" in _kinds(env, n)
    identification._set_category(env.db, n, (None, "again", "c2", depts[1]), None)
    assert n.department == depts[1]  # an AI value may be replaced by a newer AI value
    env.svc.patch(env.admin, n.id, s.NoticePatch(department=depts[2]))
    identification._set_category(env.db, n, (None, "third", "c3", depts[0]), None)
    assert (n.department, n.department_source) == (depts[2], "user")


def test_category_agent_returns_a_listed_department_in_the_same_call(env, monkeypatch):
    """One AI call, not two; an invented department is dropped rather than stored."""
    depts = departments.department_options()
    calls = []

    class G:
        def __init__(self, dept):
            self.dept = dept

        def structured_sync(self, *a, **k):
            calls.append(k["user_prompt"])
            data = SimpleNamespace(category_key=None, reason="r", department=self.dept)
            return SimpleNamespace(data=data, call_id="c")

    cand = SimpleNamespace(org_id=env.org, id="x", matched_party=None, parties=[], case_type=None,
                           court_name=None, court_level=None, our_role=None, case_status=None)
    monkeypatch.setattr(identify, "gateway_for", lambda *a: G(depts[0]))
    out = identify.pick_category_sync(env.db, cand, user_id=None)
    assert out == (None, "r", "c", depts[0]) and len(calls) == 1 and "Departments: " in calls[0]
    monkeypatch.setattr(identify, "gateway_for", lambda *a: G("Made Up"))
    assert identify.pick_category_sync(env.db, cand, user_id=None)[3] is None


def test_notice_brief_gives_the_same_case_state_on_the_list_and_the_read_path(env):
    """Ask Aegis must quote the Cases page's status on both tools, and keep the court's own word apart."""
    from app.ai.tool_registry import ListNoticesInput, NoticeRef
    from app.ai.tool_runtime import tool_runtime

    c = _case(env, status="Pending", sync_state="ok", next_hearing_date=TODAY + timedelta(days=3))
    n = env.notice(owner_user_id=env.admin.id, court_case_id=c.id, risk="low", department="Procurement")
    env.db.add_all([NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=TODAY + timedelta(days=3),
                                  source="court"),
                    NoticeHearing(org_id=env.org, notice_id=n.id, hearing_date=TODAY - timedelta(days=9),
                                  source="court", outcome="adjourned")])
    env.db.flush()
    d = env.svc.get_detail(env.admin, n.id)
    read = tool_runtime._read_notice(env.db, payload=NoticeRef(notice_id=n.id), user=env.admin)
    listed = tool_runtime._list_notices(env.db, payload=ListNoticesInput(), user=env.admin)
    row = next(x for x in listed["notices"] if x["notice_id"] == n.id)
    for b in (read, row):
        assert b["case_state"] == d.court_status == "hearing_scheduled"
        assert b["court_status"] == "Pending" and b["risk"] == "low" and b["department"] == "Procurement"
        assert b["next_hearing"] == TODAY + timedelta(days=3) and b["last_outcome"] == "adjourned"
        assert b["court_data_stale"] is False


def test_mock_category_agent_fills_a_department_with_source_ai(env):
    """Mock mode must walk the department path: the first listed option, stored as an AI suggestion."""
    cand = SimpleNamespace(org_id=env.org, id="x", matched_party=None, parties=[], case_type=None,
                           court_name=None, court_level=None, our_role=None, case_status=None)
    out = identify.pick_category_sync(env.db, cand, user_id=None)
    assert out[3] == departments.department_options()[0]
    n = env.notice(owner_user_id=env.admin.id)
    identification._set_category(env.db, n, out, None)
    assert (n.department, n.department_source) == (out[3], "ai")
