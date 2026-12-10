"""Notices API (spec 018, rows 1-37). Thin: permission + screen guards here, work in the service.

Static paths are declared before ``/{notice_id}`` so they can never be read as an id.
Who may act on one notice (owner-or-U, visibility 404) is decided in the service.
"""

from datetime import date
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool

from app.contract_files.service import ingest_upload
from app.core.deps import get_db, require_permission, require_screen_level
from app.notices import access, admin, boards, departments, hearings, search_names
from app.notices import legal_requests as legal_requests_service
from app.notices import schemas as s
from app.notices.dependencies import get_notices_service
from app.notices.registration import IncomingFile, register_notice
from app.notices.service import NoticesService

router = APIRouter(prefix="/notices", tags=["notices"])

_A = require_permission("notice:assigned")
_C = require_permission("notice:create")
_U = require_permission("notice:update")
_ADM = require_permission("admin_panel:access")  # administration; deleting destroys the trail

_NOTICES_VIEW = require_screen_level("notices", "VIEW")
_NOTICES_ADD = require_screen_level("notices", "ADD")
_NOTICES_EDIT = require_screen_level("notices", "EDIT")
_NOTICES_DELETE = require_screen_level("notices", "DELETE")

Svc = Depends(get_notices_service)


# ------------------------------------------------------------------ lists / lookups

@router.get("", response_model=s.NoticeListResponse)
def list_notices(params: Annotated[s.NoticeListParams, Query()], user=Depends(_A),
                 _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.list_notices(user, params)


@router.get("/summary", response_model=s.NoticeSummary)
def notice_summary(user=Depends(_A), _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.summary(user)


@router.get("/cases", response_model=s.CaseListResponse)
def case_list(params: Annotated[s.CaseListParams, Query()], user=Depends(_A),
              _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    return boards.cases(db, user, params)


@router.get("/week", response_model=s.NoticeWeek)
def notice_week(params: Annotated[s.WeekParams, Query()], user=Depends(_A),
                _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    return boards.week(db, user, params)


@router.get("/fix", response_model=s.FixList)
def fix_list(user=Depends(_A), _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    return boards.fix_list(db, user)


@router.get("/departments", response_model=list[str])
def department_options(user=Depends(_A), _screen=Depends(_NOTICES_VIEW)):
    return departments.department_options()


@router.post("/bulk", response_model=s.BulkResult)
def bulk_action(payload: s.BulkRequest, user=Depends(_A), _screen=Depends(_NOTICES_VIEW),
                svc: NoticesService = Svc):
    return svc.bulk(user, payload)


@router.get("/workflows", response_model=s.WorkflowListResponse)
def workflow_list(params: Annotated[s.WorkflowListParams, Query()], user=Depends(_A),
                  _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    return boards.workflows(db, user, params)


@router.get("/assignees", response_model=s.NoticeAssignees)
def notice_assignees(user=Depends(_A), _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.assignees(user)


@router.get("/categories", response_model=list[s.NoticeCategory])
def list_categories(user=Depends(_A), _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    return admin.list_categories(db, user.org_id)


@router.post("/categories", response_model=s.NoticeCategory, status_code=status.HTTP_201_CREATED)
def create_category(payload: s.NoticeCategoryCreate, user=Depends(_ADM), db=Depends(get_db)):
    return admin.create_category(db, user, payload)


@router.post("/categories/reorder", response_model=list[s.NoticeCategory])
def reorder_categories(payload: s.ReorderRequest, user=Depends(_ADM), db=Depends(get_db)):
    return admin.reorder_categories(db, user, payload.ids)


@router.patch("/categories/{category_id}", response_model=s.NoticeCategory)
def patch_category(category_id: str, payload: s.NoticeCategoryPatch, user=Depends(_ADM),
                   db=Depends(get_db)):
    return admin.patch_category(db, user, category_id, payload)


@router.get("/routing-rules", response_model=list[s.NoticeRoutingRule])
def list_routing_rules(user=Depends(_ADM), db=Depends(get_db)):
    return admin.list_rules(db, user.org_id)


@router.post("/routing-rules", response_model=s.NoticeRoutingRule,
             status_code=status.HTTP_201_CREATED)
def create_routing_rule(payload: s.NoticeRoutingRuleCreate, user=Depends(_ADM), db=Depends(get_db)):
    return admin.create_rule(db, user, payload)


@router.post("/routing-rules/reorder", response_model=list[s.NoticeRoutingRule])
def reorder_routing_rules(payload: s.ReorderRequest, user=Depends(_ADM), db=Depends(get_db)):
    return admin.reorder_rules(db, user, payload.ids)


@router.patch("/routing-rules/{rule_id}", response_model=s.NoticeRoutingRule)
def patch_routing_rule(rule_id: str, payload: s.NoticeRoutingRulePatch, user=Depends(_ADM),
                       db=Depends(get_db)):
    return admin.patch_rule(db, user, rule_id, payload)


# ------------------------------------------------------------------ create

@router.post("/upload", response_model=s.NoticeDetail, status_code=status.HTTP_201_CREATED)
async def upload_notice(
    file: UploadFile = File(...),
    received_via: s.ReceivedVia = Form(...),
    received_on: date = Form(...),
    served_on: date | None = Form(None),
    user=Depends(_C),
    _screen=Depends(_NOTICES_ADD),
    svc: NoticesService = Svc,
):
    upload = await ingest_upload(file, default_name="notice")
    # Storing and registering is blocking work: keep it off the event loop.
    notice = await run_in_threadpool(
        register_notice, svc.db, org_id=user.org_id, actor_user_id=user.id, direction="received",
        source="upload", files=[IncomingFile(upload.filename, upload.mime_type, upload.content,
                                             "original")],
        received_via=received_via, received_on=received_on, served_on=served_on)
    return await run_in_threadpool(svc.serialize_detail, user, notice)


@router.post("/outgoing", response_model=s.NoticeDetail, status_code=status.HTTP_201_CREATED)
def create_outgoing(payload: s.NoticeOutgoingCreate, user=Depends(_C),
                    _screen=Depends(_NOTICES_ADD), svc: NoticesService = Svc):
    return svc.create_outgoing(user, payload)


@router.post("/deadline-preview", response_model=s.DeadlinePreview)
def deadline_preview(payload: s.DeadlinePreviewRequest, user=Depends(_A),
                     _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.deadline_preview(payload)


# ------------------------------------------------------------------ one notice

# ------------------------------------------------------------------ search names (addendum A1)

_R = require_permission("notice:read")


@router.get("/search-names", response_model=list[s.SearchNamesEntity])
def search_names_list(user=Depends(_R), _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    return search_names.list_entities(db, user.org_id)


@router.post("/search-names/resolve", response_model=s.SearchNamesResolve)
def search_names_resolve(payload: s.NameBody, user=Depends(_R), _screen=Depends(_NOTICES_VIEW),
                         db=Depends(get_db)):
    return search_names.resolve(db, user.org_id, payload.name)


@router.post("/search-names/entities", response_model=s.SearchNamesEntity,
             status_code=status.HTTP_201_CREATED)
def search_names_create(payload: s.NameBody, user=Depends(_U), _screen=Depends(_NOTICES_EDIT),
                        db=Depends(get_db)):
    return search_names.create_entity(db, user, payload.name)


@router.post("/search-names/{entity_id}/suggest", response_model=s.AliasSuggestions)
def search_names_suggest(entity_id: str, user=Depends(_R), _screen=Depends(_NOTICES_VIEW),
                         db=Depends(get_db)):
    return search_names.suggest(db, user, entity_id)


@router.put("/search-names/{entity_id}", response_model=s.SearchNamesSaved)
def search_names_save(entity_id: str, payload: s.SearchNamesSave, user=Depends(_U),
                      _screen=Depends(_NOTICES_EDIT), db=Depends(get_db)):
    return search_names.save(db, user, entity_id, payload.aliases)


@router.get("/{notice_id}", response_model=s.NoticeDetail)
def get_notice(notice_id: str, user=Depends(_A), _screen=Depends(_NOTICES_VIEW),
               svc: NoticesService = Svc):
    return svc.get_detail(user, notice_id)


@router.patch("/{notice_id}", response_model=s.NoticeDetail)
def patch_notice(notice_id: str, payload: s.NoticePatch, user=Depends(_A),
                 _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.patch(user, notice_id, payload)


@router.delete("/{notice_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_notice(notice_id: str, user=Depends(_ADM), _screen=Depends(_NOTICES_DELETE),
                  svc: NoticesService = Svc):
    svc.delete(user, notice_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{notice_id}/documents/{document_id}", response_model=s.NoticeDetail)
def patch_document(notice_id: str, document_id: str, payload: s.DocumentPatch, user=Depends(_A),
                   _screen=Depends(_NOTICES_EDIT), svc: NoticesService = Svc):
    return svc.set_document_date(user, notice_id, document_id, payload)


@router.post("/{notice_id}/documents", response_model=s.NoticeDetail,
             status_code=status.HTTP_201_CREATED)
async def add_document(notice_id: str, file: UploadFile = File(...), user=Depends(_C),
                       _screen=Depends(_NOTICES_ADD), svc: NoticesService = Svc):
    upload = await ingest_upload(file, default_name="attachment")
    return await run_in_threadpool(
        svc.attach_document, user, notice_id,
        IncomingFile(upload.filename, upload.mime_type, upload.content, "attachment"))


@router.get("/{notice_id}/documents/{document_id}/content")
def document_content(notice_id: str, document_id: str, download: bool = Query(False),
                     user=Depends(_A), _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    content, mime, filename = svc.document_content(user, notice_id, document_id, download=download)
    safe = filename.replace('"', "").replace("\r", "").replace("\n", "")
    return Response(content, media_type=mime, headers={
        "Content-Disposition": f'{"attachment" if download else "inline"}; filename="{safe}"',
        "X-Content-Type-Options": "nosniff"})


@router.post("/{notice_id}/review", response_model=s.NoticeDetail)
def review_notice(notice_id: str, payload: s.NoticeReviewSubmit, user=Depends(_U),
                  _screen=Depends(_NOTICES_EDIT), svc: NoticesService = Svc):
    return svc.review(user, notice_id, payload)


@router.post("/{notice_id}/read-again", response_model=s.NoticeDetail,
             status_code=status.HTTP_202_ACCEPTED)
def read_again(notice_id: str, user=Depends(_U), _screen=Depends(_NOTICES_EDIT),
               svc: NoticesService = Svc):
    return svc.read_again(user, notice_id)


@router.post("/{notice_id}/acknowledge", response_model=s.NoticeDetail)
def acknowledge(notice_id: str, request: Request, user=Depends(_A),
                _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    channel = "api" if getattr(request.state, "auth_method", None) == "api_key" else "web"
    return svc.acknowledge(user, notice_id, channel=channel)


@router.post("/{notice_id}/reassign", response_model=s.NoticeDetail)
def reassign(notice_id: str, payload: s.ReassignRequest, user=Depends(_A),
             _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.reassign(user, notice_id, payload)


@router.post("/{notice_id}/draft-reply", response_model=s.NoticeDetail)
def draft_reply(notice_id: str, user=Depends(_A), _screen=Depends(_NOTICES_VIEW),
                svc: NoticesService = Svc):
    return svc.draft_reply(user, notice_id)


@router.post("/{notice_id}/response", response_model=s.NoticeDetail)
def record_response(notice_id: str, payload: s.ResponseRecord, user=Depends(_A),
                    _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.record_response(user, notice_id, payload)


@router.get("/{notice_id}/hearings", response_model=s.HearingList)
def list_hearings(notice_id: str, user=Depends(_A), _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    return hearings.list_for(db, user, access.get_visible_notice(db, user, notice_id))


@router.post("/{notice_id}/hearings", response_model=s.HearingList)
def add_hearing(notice_id: str, payload: s.HearingCreate, user=Depends(_A), _screen=Depends(_NOTICES_EDIT),
                db=Depends(get_db)):
    notice = access.get_visible_notice(db, user, notice_id, for_update=True)
    out = hearings.add(db, user, notice, payload)
    db.commit()
    return out


@router.post("/{notice_id}/hearings/{hearing_id}/outcome", response_model=s.HearingList)
def record_hearing_outcome(notice_id: str, hearing_id: str, payload: s.OutcomeRequest, user=Depends(_A),
                           _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    notice = access.get_visible_notice(db, user, notice_id, for_update=True)
    out = hearings.record_outcome(db, user, notice, hearing_id, payload)
    db.commit()
    return out


@router.post("/{notice_id}/court-updates/review", response_model=s.NoticeDetail)
def review_court_updates(notice_id: str, payload: s.ReviewUpdatesRequest, user=Depends(_A),
                         _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.review_updates(user, notice_id, payload)


@router.get("/{notice_id}/legal-requests", response_model=s.NoticeLegalRequests)
def legal_requests(notice_id: str, user=Depends(_A), _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    return legal_requests_service.list_for(db, user, notice_id)


@router.post("/{notice_id}/legal-requests", response_model=s.NoticeLegalRequest, status_code=status.HTTP_201_CREATED)
def ask_legal(notice_id: str, payload: s.LegalRequestCreate, user=Depends(_A),
              _screen=Depends(_NOTICES_VIEW), db=Depends(get_db)):
    return legal_requests_service.file(db, user, notice_id, payload)


@router.post("/{notice_id}/steps/{step_id}/complete", response_model=s.NoticeDetail)
def complete_step(notice_id: str, step_id: str, payload: s.StepCompleteRequest, user=Depends(_A),
                  _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.complete_step(user, notice_id, step_id, payload)


@router.post("/{notice_id}/settlement-offer", response_model=s.NoticeDetail)
def settlement_offer(notice_id: str, payload: s.SettlementOfferRequest, user=Depends(_A),
                     _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.settlement_offer(user, notice_id, payload)


@router.post("/{notice_id}/escalate", response_model=s.NoticeDetail)
def escalate(notice_id: str, payload: s.EscalateRequest, user=Depends(_A),
             _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.escalate(user, notice_id, payload)


@router.post("/{notice_id}/not-ours", response_model=s.NoticeDetail)
def not_ours(notice_id: str, payload: s.ReasonRequest, user=Depends(_A),
             _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.not_ours(user, notice_id, payload)


@router.post("/{notice_id}/move-to-intake", response_model=s.NoticeDetail)
def move_to_intake(notice_id: str, payload: s.NoteRequest, user=Depends(_A),
                   _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.move_to_intake(user, notice_id, payload)


@router.post("/{notice_id}/close", response_model=s.NoticeDetail)
def close_notice(notice_id: str, payload: s.NoteRequest, user=Depends(_A),
                 _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.close(user, notice_id, payload)


@router.post("/{notice_id}/mark-sent", response_model=s.NoticeDetail)
def mark_sent(notice_id: str, payload: s.MarkSentRequest, user=Depends(_A),
              _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.mark_sent(user, notice_id, payload)


@router.post("/{notice_id}/duplicate/clear", response_model=s.NoticeDetail)
def clear_duplicate(notice_id: str, user=Depends(_U), _screen=Depends(_NOTICES_EDIT),
                    svc: NoticesService = Svc):
    return svc.clear_duplicate(user, notice_id)


@router.post("/{notice_id}/legal-hold", response_model=s.NoticeDetail)
def legal_hold(notice_id: str, payload: s.LegalHoldRequest, user=Depends(_ADM),
               svc: NoticesService = Svc):
    return svc.set_legal_hold(user, notice_id, payload)


@router.post("/{notice_id}/deadlines", response_model=s.NoticeDetail,
             status_code=status.HTTP_201_CREATED)
def add_deadline(notice_id: str, payload: s.DeadlineCreate, user=Depends(_A),
                 _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.add_deadline(user, notice_id, payload)


@router.post("/{notice_id}/deadlines/{deadline_id}/confirm", response_model=s.NoticeDetail)
def confirm_deadline(notice_id: str, deadline_id: str, user=Depends(_A),
                     _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.confirm_deadline(user, notice_id, deadline_id)


@router.post("/{notice_id}/deadlines/{deadline_id}/replace", response_model=s.NoticeDetail)
def replace_deadline(notice_id: str, deadline_id: str, payload: s.DeadlineReplace,
                     user=Depends(_A), _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.replace_deadline(user, notice_id, deadline_id, payload)


@router.post("/{notice_id}/deadlines/{deadline_id}/cancel", response_model=s.NoticeDetail)
def cancel_deadline(notice_id: str, deadline_id: str, payload: s.ReasonRequest, user=Depends(_A),
                    _screen=Depends(_NOTICES_VIEW), svc: NoticesService = Svc):
    return svc.cancel_deadline(user, notice_id, deadline_id, payload)
