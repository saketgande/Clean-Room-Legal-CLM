"""Court-record API (spec 018, rows 38-46). Thin: permission + screen guards here, work in
court/service.py. Included in main.py BEFORE the notices router so its paths win."""

from fastapi import APIRouter, Depends, Query, Response

from app.core.deps import get_db, require_permission, require_screen_level
from app.notices import entities
from app.notices import schemas as ns
from app.notices.court import schemas as cs
from app.notices.court import service

router = APIRouter(prefix="/notices", tags=["notices-court"])

_A = require_permission("notice:assigned")
_U = require_permission("notice:update")
_R = require_permission("notice:read")
_ADM = require_permission("admin_panel:access")  # admin routes carry no screen guard
_VIEW = require_screen_level("notices", "VIEW")
_EDIT = require_screen_level("notices", "EDIT")


@router.get("/{notice_id}/court", response_model=cs.CourtPanel)
def court_panel(notice_id: str, user=Depends(_A), _s=Depends(_VIEW), db=Depends(get_db)):
    return service.panel(db, user, notice_id)


@router.get("/{notice_id}/court/history", response_model=cs.CourtHistory)
def court_history(notice_id: str, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
                  user=Depends(_A), _s=Depends(_VIEW), db=Depends(get_db)):
    return service.history_page(db, user, notice_id, page, page_size)


@router.get("/{notice_id}/court/runs/{run_id}", response_model=cs.CourtRun)
def court_run(notice_id: str, run_id: str, user=Depends(_A), _s=Depends(_VIEW), db=Depends(get_db)):
    return service.get_run(db, user, notice_id, run_id)


@router.post("/{notice_id}/court/refresh", response_model=cs.CourtRefreshResponse, status_code=200)
def court_refresh(notice_id: str, response: Response, user=Depends(_A), _s=Depends(_EDIT),
                  db=Depends(get_db)):
    out = service.refresh(db, user, notice_id)
    if out.outcome == "queued":
        response.status_code = 202
    return out


@router.post("/{notice_id}/court/orders/{order_id}/document", response_model=cs.CourtOrder)
def court_order_fetch(notice_id: str, order_id: str, user=Depends(_A), _s=Depends(_EDIT), db=Depends(get_db)):
    return service.fetch_order_document(db, user, notice_id, order_id)


@router.get("/{notice_id}/court/orders/{order_id}/document/content")
def court_order_content(notice_id: str, order_id: str, user=Depends(_A), _s=Depends(_VIEW),
                        db=Depends(get_db)):
    return Response(service.order_document_content(db, user, notice_id, order_id),
                    media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="court-order.pdf"',
                             "X-Content-Type-Options": "nosniff"})


@router.post("/{notice_id}/court/search", response_model=list[cs.CourtCandidate])
def court_search(notice_id: str, payload: cs.CourtSearchRequest, user=Depends(_U), _s=Depends(_EDIT),
                 db=Depends(get_db)):
    return service.search(db, user, notice_id, payload)


@router.post("/{notice_id}/court/link", response_model=cs.CourtPanel)
def court_link(notice_id: str, payload: cs.CourtLinkRequest, user=Depends(_U), _s=Depends(_EDIT),
               db=Depends(get_db)):
    return service.link(db, user, notice_id, payload.candidate_id)


@router.post("/{notice_id}/court/unlink", response_model=cs.CourtPanel)
def court_unlink(notice_id: str, payload: ns.NoteRequest, user=Depends(_U), _s=Depends(_EDIT),
                 db=Depends(get_db)):
    return service.unlink(db, user, notice_id, payload.note)


@router.post("/{notice_id}/court/leave-unlinked", response_model=cs.CourtPanel)
def court_leave_unlinked(notice_id: str, payload: ns.NoteRequest, user=Depends(_U), _s=Depends(_EDIT),
                         db=Depends(get_db)):
    return service.leave_unlinked(db, user, notice_id, payload.note)


@router.post("/{notice_id}/court/facts", response_model=cs.CourtPanel)
def court_facts(notice_id: str, payload: cs.CourtFactsRequest, user=Depends(_A), _s=Depends(_EDIT),
                db=Depends(get_db)):
    return service.add_facts(db, user, notice_id, payload)


@router.get("/court/admin", response_model=cs.CourtAdminOverview)
def court_admin(user=Depends(_ADM), db=Depends(get_db)):
    return service.admin_overview(db, user)


@router.patch("/court/settings", response_model=cs.CourtAdminOverview)
def court_settings(payload: cs.CourtSettingsPatch, user=Depends(_ADM), db=Depends(get_db)):
    return service.update_settings(db, user, payload)


@router.post("/court/refresh-stale", response_model=cs.CourtRefreshStaleResult)
def court_refresh_stale(user=Depends(_ADM), db=Depends(get_db)):
    return service.refresh_stale(db, user)


@router.post("/court/provider-check", response_model=cs.CourtProviderStatus)
def court_provider_check(user=Depends(_ADM), db=Depends(get_db)):
    return service.provider_check(db, user)


@router.get("/discovery", response_model=cs.DiscoveryResponse)
def discovery_list(params: cs.DiscoveryParams = Depends(), user=Depends(_R), _s=Depends(_VIEW),
                   db=Depends(get_db)):
    return service.discovery_list(db, user, params)


@router.get("/discovery/{candidate_id}", response_model=cs.IdentifiedCase)
def discovery_case(candidate_id: str, user=Depends(_R), _s=Depends(_VIEW), db=Depends(get_db)):
    return service.discovery_case(db, user, candidate_id)


@router.post("/discovery/{candidate_id}/confirm", response_model=cs.ConfirmResult)
def discovery_confirm(candidate_id: str, payload: cs.DecisionRequest | None = None, user=Depends(_U),
                      _s=Depends(_EDIT), db=Depends(get_db)):
    return service.confirm_case(db, user, candidate_id, payload.reason if payload else None)


@router.post("/discovery/{candidate_id}/reject", response_model=cs.IdentifiedCase)
def discovery_reject(candidate_id: str, payload: cs.DecisionRequest | None = None, user=Depends(_U),
                     _s=Depends(_EDIT), db=Depends(get_db)):
    return service.reject_case(db, user, candidate_id, payload.reason if payload else None)


@router.get("/court/identification", response_model=cs.IdentificationSettings)
def identification_settings(auto_min: float | None = Query(None, ge=0, le=1),
                            review_min: float | None = Query(None, ge=0, le=1),
                            user=Depends(_ADM), db=Depends(get_db)):
    return service.identification_settings(db, user, auto_min, review_min)


@router.patch("/court/identification", response_model=cs.IdentificationSettings)
def save_identification_settings(payload: cs.IdentificationSettingsPatch, user=Depends(_ADM),
                                 db=Depends(get_db)):
    return service.save_identification_settings(db, user, payload)


@router.get("/entities", response_model=ns.NoticeEntitiesOverview)
def entities_overview(user=Depends(_R), _s=Depends(_VIEW), db=Depends(get_db)):
    return entities.overview(db, user)


@router.post("/entities/{entity_id}/search", response_model=ns.DiscoveryStart)
def entity_search(entity_id: str, response: Response, user=Depends(_U), _s=Depends(_EDIT), db=Depends(get_db)):
    out = entities.search_now(db, user, entity_id)
    if out.started:
        response.status_code = 202
    return out
