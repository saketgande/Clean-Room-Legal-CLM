"""Executive notice views (spec 018 A5.16-A5.20). Registered before the main notices router so these static
paths are never read as a `/{notice_id}`."""

import io
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse

from app.core.audit import write_audit_log
from app.core.deps import get_db, require_permission, require_screen_level
from app.notices import admin_viewers, portfolio, reports
from app.notices.case_status import PeriodLit
from app.notices.exec_schemas import (
    DeptViewer,
    DeptViewerCreate,
    NoticeDepartmentView,
    Portfolio,
    QuarterlyReport,
)

router = APIRouter(prefix="/notices", tags=["notices"])

_R = require_permission("notice:read")
_A = require_permission("notice:assigned")
_ADM = require_permission("admin_panel:access")
_VIEW = require_screen_level("notices", "VIEW")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/portfolio", response_model=Portfolio)
def get_portfolio(period: PeriodLit = "90d", user=Depends(_R), _screen=Depends(_VIEW), db=Depends(get_db)):
    return portfolio.build(db, user, period)


@router.get("/department", response_model=NoticeDepartmentView)
def get_department(user=Depends(_A), _screen=Depends(_VIEW), db=Depends(get_db)):
    return admin_viewers.department_view(db, user)


@router.get("/reports/quarterly", response_model=QuarterlyReport)
def quarterly_report(quarter: Annotated[str, Query()], format: Literal["json", "xlsx"] = "json",
                     user=Depends(_R), _screen=Depends(_VIEW), db=Depends(get_db)):
    report = reports.build(db, user, quarter)
    write_audit_log(db, action="notice.report_exported", resource_type="notice_report", org_id=user.org_id,
                    actor_user_id=user.id, after={"quarter": quarter, "format": format})
    db.commit()
    if format == "xlsx":
        return StreamingResponse(
            io.BytesIO(reports.to_xlsx(report)), media_type=XLSX,
            headers={"Content-Disposition": f'attachment; filename="notices-{quarter}.xlsx"'})
    return report


@router.get("/admin/department-viewers", response_model=list[DeptViewer])
def list_department_viewers(user=Depends(_ADM), db=Depends(get_db)):
    return admin_viewers.list_viewers(db, user.org_id)


@router.post("/admin/department-viewers", response_model=DeptViewer, status_code=status.HTTP_201_CREATED)
def add_department_viewer(payload: DeptViewerCreate, user=Depends(_ADM), db=Depends(get_db)):
    return admin_viewers.create_viewer(db, user, payload)


@router.delete("/admin/department-viewers/{viewer_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_department_viewer(viewer_id: str, user=Depends(_ADM), db=Depends(get_db)):
    admin_viewers.delete_viewer(db, user, viewer_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
