"""Notice hearings, department / risk / counsel, change review (spec 018 T100, A5.21).

* notice: department (+ source), risk, our_counsel, business_contact_user_id
* notice_hearing: one row per (notice, hearing date)
* court_case_change: reviewed_at / reviewed_by_user_id / review_note
* data: a hearing row for each open case with a future next hearing; the A5.7 rewrite of notice
  workflows and the steps pinned on notices that have started (drop hearings / close, paper_only
  on the tasks and approvals between Acknowledge and the first reply / send step, by position).

Downgrade re-appends Hearings / Close where missing and removes paper_only. The steps it re-adds
are the starters' own, not necessarily what an org had before.

Revision ID: 0090_notice_hearings
Revises: 0089_notice_case_files
"""
import json
import uuid

import sqlalchemy as sa

from alembic import context, op

revision = "0090_notice_hearings"
down_revision = "0089_notice_case_files"
branch_labels = None
depends_on = None

OUTCOMES = (
    "adjourned", "part_heard", "reserved", "not_reached", "order_passed", "decided", "moved", "other",
)
RESULTS = ("in_favour", "against", "partly", "neutral")
DROPPED = ("hearings", "close")
READY = ("response_recorded", "notice_sent")


def _in(col: str, values) -> str:
    return f"{col} IS NULL OR {col} IN ({', '.join(repr(v) for v in values)})"


def _ck(table: str, name: str, expr: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(expr, name=op.f(f"ck_{table}_{name}"))


def _key(st: dict):
    cfg = st.get("config") or {}
    return cfg.get("notice_step") if st.get("type") == "ai_task" else None


def _shorten(steps: list) -> list | None:
    """The A5.7 shape of a notice workflow, or None when it has neither marker."""
    keys = [_key(st) for st in steps]
    if not any(k in DROPPED for k in keys) and "acknowledge" not in keys:
        return None
    out = [st for st, k in zip(steps, keys, strict=True) if k not in DROPPED]
    keys = [_key(st) for st in out]
    if "acknowledge" in keys:
        start = keys.index("acknowledge") + 1
        end = next((i for i in range(start, len(out)) if keys[i] in READY), len(out))
        for st in out[start:end]:
            if st.get("type") in ("human_task", "approval"):
                st["config"] = {**(st.get("config") or {}), "paper_only": True}
    return out


def _lengthen(steps: list) -> list | None:
    out = []
    for st in steps:
        cfg = {k: v for k, v in (st.get("config") or {}).items() if k != "paper_only"}
        out.append({**st, "config": cfg})
    have = {_key(st) for st in out}
    stage = out[-1].get("stage") if out else None
    for key, name in (("hearings", "Hearings"), ("close", "Close")):
        if key not in have:
            st = {"id": str(uuid.uuid4()), "type": "ai_task", "name": name, "config": {"notice_step": key}}
            if stage:
                st["stage"] = stage
            out.append(st)
    return out


def _rewrite(fn) -> None:
    if context.is_offline_mode():
        return  # ponytail: --sql mode can't select rows; run the rewrite online (alembic upgrade)
    bind = op.get_bind()
    flows = bind.execute(sa.text("SELECT id, criteria, steps FROM workflow")).fetchall()
    for fid, criteria, steps in flows:
        used = (criteria or {}).get("used_for") if isinstance(criteria, dict) else None
        if not (used and isinstance(used[0], dict) and used[0].get("form") == "notice"):
            continue
        new = fn(list(steps or []))
        if new is not None:
            bind.execute(
                sa.text("UPDATE workflow SET steps = CAST(:s AS json) WHERE id = :i"),
                {"s": json.dumps(new), "i": fid},
            )
    pins = bind.execute(sa.text(
        "SELECT n.id, n.workflow_steps FROM notice n WHERE n.workflow_steps IS NOT NULL AND EXISTS "
        "(SELECT 1 FROM notice_event e WHERE e.notice_id = n.id AND e.kind = 'step_completed')"
    )).fetchall()
    for nid, steps in pins:
        new = fn(list(steps or []))
        if new is not None:
            bind.execute(
                sa.text("UPDATE notice SET workflow_steps = CAST(:s AS json) WHERE id = :i"),
                {"s": json.dumps(new), "i": nid},
            )


def upgrade() -> None:
    op.add_column("notice", sa.Column("department", sa.String(60)))
    op.add_column("notice", sa.Column("department_source", sa.String(6)))
    op.add_column("notice", sa.Column("risk", sa.String(6)))
    op.add_column("notice", sa.Column("our_counsel", sa.String(300)))
    op.add_column(
        "notice",
        sa.Column("business_contact_user_id", sa.String(36), sa.ForeignKey("user.id")),
    )
    op.create_check_constraint(
        op.f("ck_notice_department_source"), "notice", _in("department_source", ("ai", "user"))
    )
    op.create_check_constraint(op.f("ck_notice_risk"), "notice", _in("risk", ("high", "medium", "low")))
    op.create_index("ix_notice_org_department", "notice", ["org_id", "department"])
    op.create_index("ix_notice_org_risk", "notice", ["org_id", "risk"])
    op.create_index("ix_notice_business_contact_user_id", "notice", ["business_contact_user_id"])

    op.create_table(
        "notice_hearing",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=False),
        sa.Column("created_by_user_id", sa.String(36)),
        sa.Column("updated_by_user_id", sa.String(36)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "notice_id", sa.String(36), sa.ForeignKey("notice.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("court_case_id", sa.String(36), sa.ForeignKey("court_case.id", ondelete="SET NULL")),
        sa.Column("hearing_date", sa.Date(), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("purpose", sa.String(300)),
        sa.Column("outcome", sa.String(20)),
        sa.Column("result", sa.String(10)),
        sa.Column("next_date", sa.Date()),
        sa.Column("note", sa.Text()),
        sa.Column("recorded_by_user_id", sa.String(36), sa.ForeignKey("user.id")),
        sa.Column("recorded_at", sa.DateTime(timezone=True)),
        _ck("notice_hearing", "source", "source IN ('court', 'person')"),
        _ck("notice_hearing", "outcome", _in("outcome", OUTCOMES)),
        _ck("notice_hearing", "result", _in("result", RESULTS)),
        _ck("notice_hearing", "result_outcome", "result IS NULL OR outcome IN ('order_passed', 'decided')"),
        sa.UniqueConstraint("notice_id", "hearing_date", name="uq_notice_hearing_notice_date"),
    )
    for col in ("org_id", "notice_id", "court_case_id", "recorded_by_user_id"):
        op.create_index(f"ix_notice_hearing_{col}", "notice_hearing", [col])
    op.create_index("ix_notice_hearing_org_date", "notice_hearing", ["org_id", "hearing_date"])
    op.create_index(
        "ix_notice_hearing_open", "notice_hearing", ["org_id", "hearing_date"],
        postgresql_where=sa.text("outcome IS NULL"),
    )

    op.add_column("court_case_change", sa.Column("reviewed_at", sa.DateTime(timezone=True)))
    op.add_column(
        "court_case_change",
        sa.Column("reviewed_by_user_id", sa.String(36), sa.ForeignKey("user.id")),
    )
    op.add_column("court_case_change", sa.Column("review_note", sa.Text()))
    op.create_index(
        "ix_court_case_change_reviewed_by_user_id", "court_case_change", ["reviewed_by_user_id"]
    )
    op.create_index(
        "ix_court_case_change_unreviewed", "court_case_change", ["court_case_id"],
        postgresql_where=sa.text("alert_kind IN ('order', 'status', 'stage') AND reviewed_at IS NULL"),
    )

    # Open cases with a future next hearing: one row each, from today on (A5.5).
    op.execute(
        """
        INSERT INTO notice_hearing
            (id, org_id, notice_id, court_case_id, hearing_date, source, purpose, created_at, updated_at)
        SELECT gen_random_uuid()::text, n.org_id, n.id, c.id, c.next_hearing_date, 'court',
               left(c.stage, 300), now(), now()
        FROM notice n JOIN court_case c ON c.id = n.court_case_id
        WHERE n.status <> 'closed' AND n.deleted_at IS NULL AND c.next_hearing_date >= CURRENT_DATE
        """
    )
    _rewrite(_shorten)


def downgrade() -> None:
    _rewrite(_lengthen)
    op.drop_index("ix_court_case_change_unreviewed", "court_case_change")
    op.drop_index("ix_court_case_change_reviewed_by_user_id", "court_case_change")
    op.drop_column("court_case_change", "review_note")
    op.drop_column("court_case_change", "reviewed_by_user_id")
    op.drop_column("court_case_change", "reviewed_at")
    op.drop_table("notice_hearing")
    op.drop_index("ix_notice_business_contact_user_id", "notice")
    op.drop_index("ix_notice_org_risk", "notice")
    op.drop_index("ix_notice_org_department", "notice")
    op.drop_constraint(op.f("ck_notice_risk"), "notice", type_="check")
    op.drop_constraint(op.f("ck_notice_department_source"), "notice", type_="check")
    for col in ("business_contact_user_id", "our_counsel", "risk", "department_source", "department"):
        op.drop_column("notice", col)
