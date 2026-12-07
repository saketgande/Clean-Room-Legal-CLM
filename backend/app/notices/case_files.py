"""One case file per court case (spec 018 A3, D1).

`case_file_for` finds it; `attach_paper` folds a paper notice into it. The unique index
`uq_notice_org_court_case` is the backstop: every path that would make a second row attaches here.
No commit: the caller owns the transaction.
"""

from __future__ import annotations

from sqlalchemy import select

from app.core.database import utcnow
from app.notices import history
from app.notices.checks import settle_review
from app.notices.models import Notice, NoticeDeadline, NoticeDocument

# The paper's own reference and dates; copied only where the case file has nothing (source A stays
# apart from the court record, source B).
_PAPER_FIELDS = ("notice_date", "received_on", "received_via", "served_on", "summary", "reading",
                 "counterparty_name", "printed_cnr", "court_name", "court_level", "case_number",
                 "case_type", "case_year")


def case_file_for(db, org_id: str, court_case_id: str) -> Notice | None:
    return db.scalar(select(Notice).where(
        Notice.org_id == org_id, Notice.court_case_id == court_case_id, Notice.deleted_at.is_(None)))


def attach_paper(db, paper: Notice, case_file: Notice, *, actor_user_id: str | None) -> Notice:
    docs = db.scalars(select(NoticeDocument).where(
        NoticeDocument.notice_id == paper.id, NoticeDocument.org_id == paper.org_id)).all()
    for d in docs:
        d.notice_id = case_file.id
    for dl in db.scalars(select(NoticeDeadline).where(
            NoticeDeadline.notice_id == paper.id, NoticeDeadline.org_id == paper.org_id,
            NoticeDeadline.kind.in_(("notice", "person")), NoticeDeadline.superseded_at.is_(None),
            NoticeDeadline.cancelled_at.is_(None))):
        dl.notice_id = case_file.id
    for col in _PAPER_FIELDS:
        if getattr(case_file, col) is None and getattr(paper, col) is not None:
            setattr(case_file, col, getattr(paper, col))
    paper.merged_into_id, paper.deleted_at = case_file.id, utcnow()
    history.record(db, case_file, action="notice.paper_attached", kind="paper_attached",
                   actor_user_id=actor_user_id, body=f"Paper notice attached from {paper.ref} ({len(docs)} files)",
                   data={"paper_id": paper.id, "files": len(docs)})
    history.record(db, paper, action="notice.merged", kind="merged", actor_user_id=actor_user_id,
                   body=f"Attached to case file {case_file.ref}", data={"case_file_id": case_file.id})
    db.flush()
    if case_file.status != "closed":
        settle_review(db, case_file, actor_user_id=actor_user_id)
    return case_file
