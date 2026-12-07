# Implementation Plan: Legal Notice Management with Court-Record Sync

Feature ID: 018-legal-notice-court-sync
Spec: ./spec.md (APPROVED)
Created: 2026-11-30
Status: APPROVED   <!-- DRAFT | APPROVED — only the user approves -->

## Architecture overview

The feature replaces the `app/notices/` register in place. It keeps the domain folder
and its conventions and grows one sub-package, `app/notices/court/`, for everything
that touches court data. The convention template is the module itself
(`app/notices/`), with `app/intake/` for routing/ingest and
`app/obligations/extraction_sweep.py` for sweep, lock and notify patterns.

```
 Upload (POST /notices/upload) ─┐
 Legal mailbox (M365 poll_mailbox, Gmail sync) ── mail.is_legal_notice ─┤
 Discovery accept (court/discovery) ─┘
          │  registration.register_notice  (validate → store bytes → rows → commit → queue job;
          │                                  any failure after save_bytes deletes the bytes)
          ▼
 job notice_reading (_run_ai_job)  → text extraction (Documents reader / extract_text / OCR)
          │                          → gateway "notice_reading_agent" (suggestions only)
          │                          → deadlines.count_deadline (code counts every date)
          ▼
 court reference?  ── yes ─→ court_match_state=queued → court tick (single-flight) → matching
          │                                                   │ linked / needs_confirmation
          ▼                                                   ▼
 checks.settle_review  (4 code checks)  ── fail ─→ Needs review / Confirm match queues
          │ pass (or reviewer confirms)
          ▼
 routing.route_notice → rule → team → owner (pick_from_pool round-robin → lead → default team)
          ▼
 alerts.alert (in-app + email row) → ack watch (*/15): remind at limit, escalate to lead at 2×limit
 deadlines reminders (daily): t7 / t3 / due / overdue per deadline, once per stage
 court tick (*/2) + schedule (01:00 UTC) + discovery (01:30 UTC): refresh → poll → read → diff →
          changes / hearing deadlines / orders → order text → job notice_order_reading
```

Touched existing modules (small, named edits only): `app/intake/teams.py` (two
`pick_from_pool` keyword arguments, `is_lead`), `app/intake/{models,schemas}.py`
(`is_lead`), `app/intake/ingest.py` + `gmail_sync.py` (one hook each),
`app/parties/{models,routes,service}.py` (`aliases`), `app/core/config.py`,
`app/core/rbac.py`, `app/menu_security/catalog.py`, `app/ai/*` (three standalone
agents replace one), `app/integrations/` (new `ecourts.py`, Claude mock payloads),
`app/jobs/{tasks,celery_app}.py`, `app/main.py`, `app/ai/tool_runtime.py` +
`tool_registry.py` (assistant notice tools re-pointed).

The **only** code that makes HTTP calls to eCourtsIndia is
`app/integrations/ecourts.py`. Everything in `app/notices/court/` calls it through
`court/provider_calls.py` (gate, rate limit, spend ledger). All provider work runs
inside one single-flight Celery loop (Postgres advisory lock), which is how
"never twice at once", "10 concurrent" and "100/min" are met structurally.

## Path mapping (ownership boundaries for THIS feature — exact files)

| Agent | Files in this feature |
|---|---|
| db-engineer | `backend/app/notices/models.py` (rewrite), `backend/app/notices/court/__init__.py` (empty), `backend/app/notices/court/models.py` (new), `backend/app/parties/models.py` (`LegalEntity.aliases`), `backend/app/intake/models.py` (`IntakeTeamMember.is_lead` + index), `backend/app/models.py` (registry + `__all__`), `backend/alembic/versions/0084_notice_court_sync.py`, `backend/alembic/versions/0085_notice_assigned_perm.py` |
| backend-dev | **notices core:** `backend/app/notices/{schemas,service,routes,dependencies,access,history,registration,reading,checks,routing,deadlines,alerts,admin,reports,mail,drafting}.py`; delete `backend/app/notices/extraction.py`. **court:** `backend/app/notices/court/{schemas,routes,service,provider_calls,matching,sync,orders,discovery,spend,policy}.py`. **integrations:** `backend/app/integrations/ecourts.py`, `backend/app/integrations/_ecourts_mock.py`, `backend/app/integrations/_claude_mock.py`. **AI:** `backend/app/ai/schemas.py` (3 output models), `backend/app/ai/agent_catalog.py`, `backend/app/ai/gateway/features.py`, `backend/app/ai/prompt_versions.py`, `backend/app/ai/tool_runtime.py`, `backend/app/ai/tool_registry.py`. **shared:** `backend/app/intake/teams.py`, `backend/app/intake/schemas.py`, `backend/app/intake/ingest.py`, `backend/app/intake/gmail_sync.py`, `backend/app/parties/routes.py`, `backend/app/parties/service.py`, `backend/app/core/config.py`, `backend/app/core/rbac.py`, `backend/app/menu_security/catalog.py`, `backend/app/jobs/tasks.py`, `backend/app/jobs/celery_app.py`, `backend/app/main.py`. **config files:** `docker-compose.override.yml`, `deploy/backend.env.example`, `backend/.env.example`. **tests (new):** `backend/tests/test_notice_registration.py`, `test_notice_mailbox.py`, `test_notice_reading_checks.py`, `test_notice_routing_ack.py`, `test_notice_deadlines.py` (rewrite of the existing file), `test_notice_actions.py`, `test_notice_visibility.py`, `test_notice_search_reports.py`, `test_notice_admin.py`, `test_ecourts_provider.py`, `test_court_matching.py`, `test_court_panel_refresh.py`, `test_court_sync.py`, `test_court_failures.py`, `test_court_spend_gate.py`, `test_court_orders.py`, `test_court_discovery.py`. **tests (edit):** `backend/tests/conftest.py`, `test_phase10_security_hardening.py`, `test_notice_reminder_stages.py`, `test_notice_response_draft.py`, `test_ai_gateway_phase3.py`, `test_upload_ingest_shared.py`, `test_async_paths_offload_blocking_work.py`, `test_assistant_tools_contract_access.py`, `test_query_contracts_tool.py`, `test_screen_level_enforcement.py` (only if a name moves; the plan keeps `_NOTICES_EDIT`), `test_agent_catalog.py` (if it lists keys). **tests (delete):** `backend/tests/test_notice_deadline_posture.py`, `backend/tests/test_notice_extraction.py` |
| frontend-dev | `frontend/src/lib/types.ts` (replace the "Notice register" block, extend `LegalEntity`, `IntakeTeamMember`), `frontend/src/lib/endpoints.ts` (replace `noticesApi`, add `courtApi`, `noticeAdminApi`; `partiesApi` unchanged signatures), `frontend/src/lib/api.ts` (add `apiBlob`), `frontend/src/app/(app)/notices/page.tsx`, `_filters.tsx`, `_notice-table.tsx`, `_possible-cases.tsx`, `_upload-modal.tsx`, `_outgoing-modal.tsx`, `shared.ts`, `shared.test.ts`; `frontend/src/app/(app)/notices/[id]/page.tsx`, `_document-viewer.tsx`, `_reading-panel.tsx`, `_review-form.tsx`, `_deadlines-panel.tsx`, `_court-panel.tsx`, `_ownership-panel.tsx`, `_timeline.tsx`, `_action-bar.tsx`, `_action-modals.tsx`; `frontend/src/app/(app)/notices/[id]/review/page.tsx`; `frontend/src/app/(app)/notices/[id]/match/page.tsx`; `frontend/src/app/(app)/notices/reports/page.tsx`; `frontend/src/app/(app)/admin/page.tsx` (NAV + two tabs), `_notice-routing.tsx`, `_court-data.tsx`, `_parties-register.tsx` (aliases), `_roles-teams-forms.tsx` (lead toggle); `frontend/src/components/assistant-workspace.tsx` (drop `create_notice` copy); vitest: `notices/shared.test.ts`, `notices/_notice-table.test.tsx`, `notices/[id]/_court-panel.test.tsx`, `notices/[id]/_action-bar.test.tsx`, `admin/_notice-routing.test.tsx` |
| qa-engineer | `specs/018-legal-notice-court-sync/verification.md` |

Shared-hotspot note (these serialize across tasks):
- `backend/app/models.py` — db-engineer task only.
- `backend/app/jobs/tasks.py` and `backend/app/jobs/celery_app.py` — touched by Phase A
  (reading job, ack watch, reminders, email delivery), B (court tick), C (schedule),
  D (order job, discovery). One task per phase; never two at once.
- `backend/app/notices/schemas.py` and `backend/app/notices/court/schemas.py` — written
  once, complete, in the first backend task (frozen below); later tasks only import.
- `backend/app/core/config.py`, `rbac.py`, `menu_security/catalog.py`,
  `tests/conftest.py`, `tests/test_phase10_security_hardening.py` — same first task.
- `frontend/src/lib/types.ts`, `endpoints.ts`, `api.ts` — written once, complete, in
  the first frontend task; page tasks only import.
- `frontend/src/components/ui.tsx` — **not touched** (every primitive needed exists).
- `frontend/src/app/(app)/admin/page.tsx` — one task (adds both admin tabs).

## Interface freeze (contract-first — fixed before implementation starts)

### Conventions that apply to every endpoint

- Prefix `/api/v1`. All paths below are relative to it.
- **Permission strings.** New: `notice:assigned` ("may see and act on notices assigned
  to you or your team"). Existing, meaning changed: `notice:read` = sees every notice
  and the queues; `notice:create` = upload / record outgoing / attach files;
  `notice:update` = acts on any notice (review, link cases, act for the owner, accept or
  dismiss possible cases). `admin_panel:access` = administration. Below,
  **A** = `require_permission("notice:assigned")`, **R** = `notice:read`,
  **C** = `notice:create`, **U** = `notice:update`, **ADM** = `admin_panel:access`.
- **Visibility (every notice-scoped route).** `access.get_visible_notice` returns
  **404 `"Notice not found"`** for a notice in another org, soft-deleted, or not
  visible to the caller (a user without `notice:read` sees only
  `owner_user_id == user.id` or `team_id` ∈ the caller's active team memberships).
  Never 403 for an invisible notice.
- **Owner-or-U actions.** Caller must hold A, see the notice, and be the owner or hold
  U; otherwise **403 `"Only the notice's owner or the legal team can do this."`**
- **Queues.** Needs review / Confirm match tabs and possible-cases routes need R; the
  `tab` filter values `needs_review`/`confirm_match` return 403 without R.
- **Screen level.** Routes keep the tranche-1 screen guard (wired as
  `_screen=Depends(...)`, never as the service): `_NOTICES_VIEW =
  require_screen_level("notices","VIEW")` on every A route, `_NOTICES_ADD` on
  upload/outgoing/attach, `_NOTICES_EDIT` on U-only routes, `_NOTICES_DELETE` on
  DELETE. Admin routes (ADM) have no screen guard (same as `/legal-entities`).
- **Errors.** `HTTPException(status, "plain sentence")`; body `{"detail": "..."}`.
  422 also for Pydantic validation (FastAPI default body).
- **Types.** `date` = `"YYYY-MM-DD"`, `datetime` = ISO 8601 with offset, money =
  JSON number (INR, ex-GST, 4 dp max). Response models are the Pydantic classes named
  in the table; their fields are exactly the TS interfaces with the same name in
  "Frontend TypeScript models" (TS `string|null` ↔ `str | None`, `number /*int*/` ↔
  `int`, `number` ↔ `float`, `T[]` ↔ `list[T]`). Request models are spelled out in
  full below with constraints.

### API contract

Core router `backend/app/notices/routes.py` (prefix `/notices`; static paths declared
before `/{notice_id}`):

| # | Method | Path | Permission | Request | Response | Errors |
|---|---|---|---|---|---|---|
| 1 | GET | /notices | A (+R for queue tabs) | query `NoticeListParams` | 200 `NoticeListResponse` | 403 (queue tab w/o R), 422 |
| 2 | GET | /notices/summary | A | — | 200 `NoticeSummary` | — |
| 3 | GET | /notices/reports | A | — | 200 `NoticeReports` | — |
| 4 | GET | /notices/assignees | A | — | 200 `NoticeAssignees` | — |
| 5 | GET | /notices/categories | A | — | 200 `NoticeCategory[]` (all, incl. inactive, by sort_order) | — |
| 6 | POST | /notices/categories | ADM | `NoticeCategoryCreate` | 201 `NoticeCategory` | 403, 409 (key/name taken), 422 |
| 7 | PATCH | /notices/categories/{category_id} | ADM | `NoticeCategoryPatch` | 200 `NoticeCategory` | 403, 404, 409, 422 |
| 8 | POST | /notices/categories/reorder | ADM | `ReorderRequest` | 200 `NoticeCategory[]` | 403, 422 (ids not exactly the org's set) |
| 9 | GET | /notices/routing-rules | ADM | — | 200 `NoticeRoutingRule[]` | 403 |
| 10 | POST | /notices/routing-rules | ADM | `NoticeRoutingRuleCreate` | 201 `NoticeRoutingRule` | 403, 404 (team/category/entity not in org), 422 |
| 11 | PATCH | /notices/routing-rules/{rule_id} | ADM | `NoticeRoutingRulePatch` | 200 `NoticeRoutingRule` | 403, 404, 422 |
| 12 | POST | /notices/routing-rules/reorder | ADM | `ReorderRequest` | 200 `NoticeRoutingRule[]` | 403, 422 |
| 13 | POST | /notices/upload | C + ADD | multipart (below) | 201 `NoticeDetail` | 403, 413, 415, 422 (empty / infected / bad field), 503 (AV unavailable) |
| 14 | POST | /notices/outgoing | C + ADD | `NoticeOutgoingCreate` | 201 `NoticeDetail` | 403, 404 (entity/category), 422 |
| 15 | POST | /notices/deadline-preview | A | `DeadlinePreviewRequest` | 200 `DeadlinePreview` | 422 |
| 16 | GET | /notices/{notice_id} | A + visible | — | 200 `NoticeDetail` | 404 |
| 17 | PATCH | /notices/{notice_id} | A + owner-or-U | `NoticePatch` | 200 `NoticeDetail` | 403, 404, 409 (closed), 422 |
| 18 | DELETE | /notices/{notice_id} | ADM + DELETE screen | — | 204 | 403, 404, 409 (`"This notice is under legal hold and cannot be deleted."`, audited) |
| 19 | POST | /notices/{notice_id}/documents | C + ADD + visible | multipart `file` | 201 `NoticeDetail` | 403, 404, 409 (closed), 413, 415, 422, 503 |
| 20 | GET | /notices/{notice_id}/documents/{document_id}/content | A + visible | query `download: bool = false` | 200 bytes (`Content-Type` = stored type, `Content-Disposition` inline/attachment, `X-Content-Type-Options: nosniff`) | 404 |
| 21 | POST | /notices/{notice_id}/review | U + EDIT | `NoticeReviewSubmit` | 200 `NoticeDetail` | 403, 404, 409 (reading/matching in progress, closed), 422 (confirm without category or entity) |
| 22 | POST | /notices/{notice_id}/read-again | U + EDIT | — | 202 `NoticeDetail` | 403, 404, 409 (reading in progress, no document, closed) |
| 23 | POST | /notices/{notice_id}/acknowledge | A + owner-or-U | — | 200 `NoticeDetail` | 403, 404, 409 (already acknowledged / closed / no owner) |
| 24 | POST | /notices/{notice_id}/reassign | A + owner-or-U | `ReassignRequest` | 200 `NoticeDetail` | 403, 404 (user/team not in org), 409 (closed), 422 (user not active, same owner) |
| 25 | POST | /notices/{notice_id}/draft-reply | A + owner-or-U | — | 200 `NoticeDetail` | 403, 404, 409 (closed) |
| 26 | POST | /notices/{notice_id}/response | A + owner-or-U | `ResponseRecord` | 200 `NoticeDetail` | 403, 404, 409 (draft or closed), 422 |
| 27 | POST | /notices/{notice_id}/escalate | A + owner-or-U | `EscalateRequest` | 200 `NoticeDetail` | 403, 404, 409 (already linked to a request / closed / draft), 422 |
| 28 | POST | /notices/{notice_id}/not-ours | A + owner-or-U | `ReasonRequest` | 200 `NoticeDetail` | 403, 404, 409 (closed), 422 (reason missing/short) |
| 29 | POST | /notices/{notice_id}/move-to-intake | A + owner-or-U | `NoteRequest` | 200 `NoticeDetail` | 403, 404, 409 (closed) |
| 30 | POST | /notices/{notice_id}/close | A + owner-or-U | `NoteRequest` | 200 `NoticeDetail` | 403, 404, 409 (`"This notice is already closed."`; closed_at unchanged) |
| 31 | POST | /notices/{notice_id}/mark-sent | A + owner-or-U | `MarkSentRequest` | 200 `NoticeDetail` | 403, 404, 409 (not an outgoing draft) |
| 32 | POST | /notices/{notice_id}/duplicate/clear | U + EDIT | — | 200 `NoticeDetail` | 403, 404, 409 (not flagged) |
| 33 | POST | /notices/{notice_id}/legal-hold | ADM | `LegalHoldRequest` | 200 `NoticeDetail` | 403, 404 |
| 34 | POST | /notices/{notice_id}/deadlines | A + owner-or-U | `DeadlineCreate` | 201 `NoticeDetail` | 403, 404, 409 (closed), 422 |
| 35 | POST | /notices/{notice_id}/deadlines/{deadline_id}/confirm | A + owner-or-U | — | 200 `NoticeDetail` | 403, 404, 409 (nothing to confirm / not active) |
| 36 | POST | /notices/{notice_id}/deadlines/{deadline_id}/replace | A + owner-or-U | `DeadlineReplace` | 200 `NoticeDetail` | 403, 404, 409 (not active), 422 |
| 37 | POST | /notices/{notice_id}/deadlines/{deadline_id}/cancel | A + owner-or-U | `ReasonRequest` | 200 `NoticeDetail` | 403, 404, 409 (not active), 422 |

Court router `backend/app/notices/court/routes.py` (also prefix `/notices`; **included
in `main.py` before the core router**):

| # | Method | Path | Permission | Request | Response | Errors |
|---|---|---|---|---|---|---|
| 38 | GET | /notices/{notice_id}/court | A + visible | — | 200 `CourtPanel` | 404 |
| 39 | GET | /notices/{notice_id}/court/history | A + visible | query `page:int=1, page_size:int=50 (≤200)` | 200 `CourtHistory` | 404, 409 (no case linked) |
| 40 | GET | /notices/{notice_id}/court/runs/{run_id} | A + visible | — | 200 `CourtRun` | 404 (run not on this notice's case) |
| 41 | POST | /notices/{notice_id}/court/refresh | A + visible | — | 202 `CourtRefreshResponse` (outcome `queued`) / 200 (outcome `gate_closed` or `already_running`) | 404, 409 (no case linked), **429** (5 presses in rolling 60 min; header `Retry-After: <seconds>`; detail `"You have used Refresh now 5 times in the last hour. You can refresh again at HH:MM."`; no provider call, no run row) |
| 42 | POST | /notices/{notice_id}/court/search | U + EDIT | `CourtSearchRequest` | 200 `CourtCandidate[]` | 403, 404, 409 (court sync off: `"Court data is switched off."`), 422 (no criterion; typed identifier resolves to a tribunal: `"Tribunal case IDs must be picked from search results."`), 502 (provider error, plain reason) |
| 43 | POST | /notices/{notice_id}/court/link | U + EDIT | `CourtLinkRequest` | 200 `CourtPanel` | 403, 404 (candidate not this notice's), 409 (closed) |
| 44 | POST | /notices/{notice_id}/court/unlink | U + EDIT | `NoteRequest` | 200 `CourtPanel` | 403, 404, 409 (not linked) |
| 45 | POST | /notices/{notice_id}/court/leave-unlinked | U + EDIT | `NoteRequest` | 200 `CourtPanel` | 403, 404, 409 (state is not `needs_confirmation`) |
| 46 | POST | /notices/{notice_id}/court/facts | A + owner-or-U | `CourtFactsRequest` | 200 `CourtPanel` | 403, 404, 409 (closed), 422 (no fact given) |
| 47 | GET | /notices/court/possible-cases | R | query `page, page_size` | 200 `PossibleCasesResponse` (pending only, newest filing first) | 403 |
| 48 | POST | /notices/court/possible-cases/{candidate_id}/accept | U + EDIT | — | 201 `NoticeDetail` | 403, 404, 409 (not pending) |
| 49 | POST | /notices/court/possible-cases/{candidate_id}/dismiss | U + EDIT | — | 200 `CourtCandidate` | 403, 404, 409 (not pending) |
| 50 | GET | /notices/court/admin | ADM | — | 200 `CourtAdminOverview` | 403 |
| 51 | PATCH | /notices/court/settings | ADM | `CourtSettingsPatch` (`extra="forbid"`) | 200 `CourtAdminOverview` | 403, 422 (unknown field such as a sync switch, bad thresholds) |
| 52 | POST | /notices/court/provider-check | ADM | — | 200 `CourtProviderStatus` | 403 |

Changed existing endpoints (shape additions only, permissions unchanged):

| Method | Path | Permission | Change |
|---|---|---|---|
| GET/POST/PATCH | /legal-entities, /legal-entities/{entity_id} | `intake:create` (GET) / ADM (write) | `EntityIn`, `EntityPatch` gain `aliases: list[str] | None`; `EntityOut` gains `aliases: list[str]`. Each alias stripped, 1–200 chars, ≤ 20, de-duplicated case-insensitively, an alias equal to the entity's own name dropped. 422 otherwise. |
| GET/POST/PATCH | /intake/teams, /intake/teams/{team_id} | unchanged | `TeamMemberSpec.is_lead: bool = False`; `TeamMemberResponse.is_lead: bool`. More than one lead in a submitted member list → 422 `"A team has one lead."` A lead must be an active member. |

Removed endpoints: every current `/notices*` route (`GET /notices`, `/notices/summary`,
`POST /notices`, `/notices/extract`, `/notices/run-reminders`, `PATCH/DELETE
/notices/{id}`, `/status`, `/draft-response`, `/escalate`, `/notes`, `/documents`,
`DELETE /documents/{id}`).

**Endpoint count: 52 new (37 core + 15 court) + 2 existing groups extended.**

#### Request models (full)

```python
# backend/app/notices/schemas.py
ReceivedVia = Literal["courier", "process_server", "post", "email", "hand", "other"]
Priority = Literal["Critical", "High", "Medium", "Low"]
CourtLevelLit = Literal["SC", "HC", "DC", "TRIBUNAL"]

# 1. GET /notices query
class NoticeListParams(BaseModel):
    tab: Literal["open", "needs_review", "confirm_match", "closed", "all"] = "open"
    q: str | None = Field(None, max_length=200)          # ref, subject, counterparty, case no., CNR, full text
    legal_entity_id: str | None = None
    category_id: str | None = None
    team_id: str | None = None
    owner_user_id: str | None = None
    status: Literal["draft","open","acknowledged","responded","escalated","closed"] | None = None
    priority: Priority | None = None
    direction: Literal["received", "sent"] | None = None
    court_level: CourtLevelLit | None = None
    court: str | None = Field(None, max_length=200)      # court name contains (notice or linked case)
    case_number: str | None = Field(None, max_length=120)  # matches case_number OR printed/linked CNR
    received_from: date | None = None
    received_to: date | None = None
    deadline_from: date | None = None                    # next active deadline due_date range
    deadline_to: date | None = None
    unacknowledged: bool = False                         # owner set, not acknowledged, status not responded/closed
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=200)

# 13. POST /notices/upload  (multipart/form-data)
#   file: UploadFile (required; read via contract_files.service.ingest_upload)
#   received_via: ReceivedVia (required)
#   received_on: date (required)
#   served_on: date | None

# 14.
class DeadlineEntry(BaseModel):
    due_date: date
    title: str = Field(min_length=1, max_length=300)

class NoticeOutgoingCreate(BaseModel):
    subject: str = Field(min_length=1, max_length=300)
    counterparty_name: str = Field(min_length=1, max_length=300)
    legal_entity_id: str
    category_id: str                                     # must be active
    notice_date: date | None = None
    summary: str | None = Field(None, max_length=5000)
    priority: Priority | None = None                     # person-set when given
    reply_deadline: DeadlineEntry | None = None          # becomes a kind="person" deadline

# 15.
class DeadlineFactsIn(BaseModel):                       # mirrors TS NoticeDeadlineFacts
    stated: bool = False
    explicit_date: date | None = None
    period_count: int | None = Field(None, ge=0, le=3650)
    period_unit: Literal["days", "business_days", "weeks", "months"] | None = None
    clear_days: bool = False
    runs_from: Literal["notice_date", "receipt", "service", "order_date", "other"] | None = None
    runs_from_text: str | None = Field(None, max_length=300)
    quote: str | None = Field(None, max_length=1000)

class DeadlinePreviewRequest(BaseModel):
    deadline_facts: DeadlineFactsIn
    notice_date: date | None = None
    received_on: date | None = None
    served_on: date | None = None

# 17. Only fields present in model_fields_set are applied; null clears a nullable field.
class NoticePatch(BaseModel):
    subject: str | None = Field(None, min_length=1, max_length=300)
    summary: str | None = Field(None, max_length=5000)
    counterparty_name: str | None = Field(None, max_length=300)
    notice_date: date | None = None
    received_on: date | None = None
    served_on: date | None = None
    received_via: ReceivedVia | None = None
    priority: Priority | None = None                     # sets priority_set_by="person"
    draft_reply: str | None = Field(None, max_length=50000)

# 21.
class PartyIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    role: Literal["petitioner","respondent","complainant","accused","applicant","appellant","other"]

class NoticeReviewSubmit(BaseModel):                    # same set-semantics as NoticePatch
    category_id: str | None = None
    legal_entity_id: str | None = None
    subject: str | None = Field(None, min_length=1, max_length=300)
    summary: str | None = Field(None, max_length=5000)
    counterparty_name: str | None = Field(None, max_length=300)
    notice_date: date | None = None
    received_on: date | None = None
    served_on: date | None = None
    court_name: str | None = Field(None, max_length=300)
    court_level: CourtLevelLit | None = None
    case_number: str | None = Field(None, max_length=120)
    case_type: str | None = Field(None, max_length=120)
    case_year: int | None = Field(None, ge=1950, le=2100)
    printed_cnr: str | None = Field(None, pattern=r"^[A-Z0-9]{16}$")
    parties: list[PartyIn] | None = Field(None, max_length=50)
    deadline_facts: DeadlineFactsIn | None = None
    priority: Priority | None = None
    confirm: bool = False      # True = reviewer takes responsibility; needs category + entity set

# 24.
class ReassignRequest(BaseModel):
    owner_user_id: str
    team_id: str | None = None   # omitted = unchanged; explicit null = no team
    reason: str | None = Field(None, max_length=1000)

# 26.
class ResponseRecord(BaseModel):
    summary: str = Field(min_length=1, max_length=10000)
    responded_on: date

class EscalateRequest(BaseModel):                       # 27
    reason: str = Field(min_length=3, max_length=2000)

class ReasonRequest(BaseModel):                         # 28, 37
    reason: str = Field(min_length=3, max_length=2000)

class NoteRequest(BaseModel):                           # 29, 30, 44, 45
    note: str | None = Field(None, max_length=2000)

class MarkSentRequest(BaseModel):                       # 31
    sent_on: date

class LegalHoldRequest(BaseModel):                      # 33
    on: bool

class DeadlineCreate(DeadlineEntry): ...               # 34

class DeadlineReplace(BaseModel):                       # 36
    due_date: date
    note: str = Field(min_length=1, max_length=1000)

class NoticeCategoryCreate(BaseModel):                  # 6
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_]{1,59}$")
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)

class NoticeCategoryPatch(BaseModel):                   # 7 (key is immutable)
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)
    active: bool | None = None

class ReorderRequest(BaseModel):                        # 8, 12
    ids: list[str] = Field(min_length=1)

class NoticeRoutingRuleCreate(BaseModel):               # 10
    name: str = Field(min_length=1, max_length=120)
    category_id: str | None = None
    legal_entity_id: str | None = None
    court_level: CourtLevelLit | None = None
    match_priority: Priority | None = None
    team_id: str
    ack_limit_minutes: int = Field(ge=15, le=43200)
    priority: Priority
    active: bool = True

class NoticeRoutingRulePatch(BaseModel):                # 11 — set-semantics; null clears a condition
    name: str | None = Field(None, min_length=1, max_length=120)
    category_id: str | None = None
    legal_entity_id: str | None = None
    court_level: CourtLevelLit | None = None
    match_priority: Priority | None = None
    team_id: str | None = None
    ack_limit_minutes: int | None = Field(None, ge=15, le=43200)
    priority: Priority | None = None
    active: bool | None = None

# backend/app/notices/court/schemas.py
class CourtSearchRequest(BaseModel):                    # 42 — at least one of cnr / case_number / party_name
    cnr: str | None = Field(None, pattern=r"^[A-Z0-9]{16}$")
    case_number: str | None = Field(None, max_length=120)
    court_level: CourtLevelLit | None = None
    filing_year: int | None = Field(None, ge=1950, le=2100)
    party_name: str | None = Field(None, min_length=2, max_length=300)

class CourtLinkRequest(BaseModel):                      # 43 — only a candidate row can be linked
    candidate_id: str

class CourtOrderFact(BaseModel):
    order_date: date
    description: str = Field(min_length=1, max_length=500)

class CourtFactsRequest(BaseModel):                     # 46 — at least one field
    next_hearing_date: date | None = None
    status: str | None = Field(None, min_length=1, max_length=200)
    stage: str | None = Field(None, min_length=1, max_length=200)
    order: CourtOrderFact | None = None

class CourtSettingsPatch(BaseModel):                    # 51
    model_config = ConfigDict(extra="forbid")
    monthly_budget_inr: float | None = Field(None, ge=0)          # null = no budget set
    alert_thresholds_pct: list[int] | None = Field(None, min_length=1, max_length=3)
    # validator: each 1..200, strictly ascending, unique
```

Example bodies:

```json
// POST /notices/{id}/review
{"category_id":"c-1","legal_entity_id":"le-1","received_on":"2026-11-28",
 "deadline_facts":{"stated":true,"explicit_date":null,"period_count":15,"period_unit":"days",
   "clear_days":false,"runs_from":"receipt","runs_from_text":"receipt of this notice",
   "quote":"reply within 15 days of receipt of this notice"},
 "confirm":true}
// POST /notices/deadline-preview → 200
{"due":"2026-12-13","formula":"due 13 Dec 2026 = received 28 Nov 2026 + 15 days","reason":null,"needs_person":false}
// POST /notices/{id}/court/refresh → 202
{"outcome":"queued","message":"Checking the court record now.","run":{"id":"r-1","trigger":"manual",
 "status":"queued","result":null,"error_code":null,"error_message":null,
 "requested_by":{"id":"u-1","name":"Priya Shah"},"queued_at":"2026-11-30T09:00:00+00:00",
 "started_at":null,"finished_at":null,"cost_inr":0,"fields_changed":[]},
 "remaining_this_hour":4,"next_allowed_at":null}
// POST /notices/court/possible-cases/{id}/accept → 201 NoticeDetail with
//   category:null, priority:null, review_state:"needs_review", failed_checks:["category", ...]
```

#### Audit actions (every mutation writes `write_audit_log` AND a `notice_event` row in the same transaction via `history.record`)

Actor = the user, or `None` ("system") for scheduled/worker work. Edits carry
`before`/`after`.

| Mutation | audit `action` | notice_event `kind` |
|---|---|---|
| upload / mail / discovery registration | `notice.registered` | `registered` |
| attach file | `notice.document.added` | `document_added` |
| view / download original | `notice.document.viewed` / `notice.document.downloaded` | `document_viewed` / `document_downloaded` |
| duplicate flagged / cleared | `notice.duplicate_flagged` / `notice.duplicate_cleared` | same |
| AI reading done / failed / re-run | `notice.read` / `notice.reading_failed` / `notice.read_again` | `read` / `reading_failed` / `read_again` |
| checks evaluated | `notice.checks_evaluated` (after: checks) | `checks_passed` / `checks_failed` |
| PATCH / review correction / review confirm | `notice.edited` / `notice.reviewed` (before/after per field) | `edited` / `reviewed` |
| routing decision / assignment / reassignment | `notice.routed` / `notice.assigned` / `notice.reassigned` (from, to, by) | `routed` / `assigned` / `reassigned` |
| alert written (each recipient, each channel) | `notice.alert_sent` (event_type, channel, status) | `alert_sent` |
| acknowledge / ack reminder / ack escalation | `notice.acknowledged` (user, time, channel) / `notice.ack_reminded` / `notice.ack_escalated` | same names minus prefix |
| deadline created / superseded / confirmed / cancelled / reminder | `notice.deadline.created|superseded|confirmed|cancelled` / `notice.reminder_sent` | `deadline_created` … / `reminder_sent` |
| draft reply / record response / mark sent | `notice.reply_drafted` / `notice.response_recorded` / `notice.marked_sent` | same |
| escalate / not ours / move to intake / close | `notice.escalated` / `notice.not_ours` / `notice.moved_to_intake` / `notice.closed` | same |
| legal hold / delete / refused delete | `notice.legal_hold_changed` / `notice.deleted` / `notice.delete_refused` | same |
| court link / unlink / leave unlinked / needs confirmation / search | `notice.court.linked|unlinked|left_unlinked|needs_confirmation|searched` | `case_linked` … |
| Refresh now | `notice.court.refresh_requested` (outcome) | `court_refresh_requested` |
| court fact entered / replaced by court data | `notice.court.fact_entered` / `court_case.fact_replaced` | `court_fact_entered` / `court_fact_replaced` |
| every court check | `court_case.checked` (result, error_code, cost_inr, fields_changed) | `court_checked` on each linked notice |
| every detected change | `court_case.changed` (field, old, new, provider_updated_at, fetched_at) | `court_changed` on each linked notice |
| new order seen / order deadline read | `court_case.order_found` / `court_case.order_read` | `order_found` |
| discovery accept / dismiss | `court_discovery.accepted` / `court_discovery.dismissed` | `registered` on the new notice |
| category create / update / reorder | `notice_category.created|updated|reordered` | — (not notice-scoped) |
| routing rule create / update / reorder | `notice_routing_rule.created|updated|reordered` | — |
| alias change | `legal_entity.updated` (existing; `after` now includes aliases) | — |
| team lead change | `intake.team.updated` (existing; `after` includes lead user id) | — |
| budget / thresholds | `court_settings.updated` | — |
| gate observed changed | `court_sync.gate_changed` (before/after enabled, environment) | — |
| provider key check / auth block | `court_provider.checked` / `court_provider.blocked` | — |
| spend threshold alert | `court_spend.threshold_alerted` (month, pct) | — |

### Database schema

Conventions: every model composes `TableNameMixin, IdMixin, OrgScopedMixin,
TimestampMixin, Base` (+ `ActorTrackedMixin` unless noted). `id` = `varchar(36)`
via `new_uuid()`. `org_id` = `varchar(36) NOT NULL` + index (no FK, matching every
existing model). Enum-ish columns are validated `varchar` with a named `CHECK`
(the codebase never uses DB enums). Every FK has an index.

**Dropped (FR-009):** `notice_event`, `notice_document`, `notice` (all rows lost by
design). Sequence `notice_ref_seq` is **kept** so a new notice ID never repeats an
old one (FR-002).

#### `notice` (model `Notice`, also `SoftDeleteMixin`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; indexed |
| ref | varchar(20) | NOT NULL; `"NOT-" || nextval('notice_ref_seq')`; UNIQUE `uq_notice_org_ref (org_id, ref)` |
| direction | varchar(10) | NOT NULL; CHECK in (received, sent) |
| source | varchar(20) | NOT NULL; CHECK in (upload, email, discovery, outgoing) |
| source_message_id | varchar(255) | NULL; partial UNIQUE `uq_notice_org_source_message (org_id, source_message_id) WHERE source_message_id IS NOT NULL` |
| status | varchar(20) | NOT NULL default 'open'; CHECK in (draft, open, acknowledged, responded, escalated, closed) |
| closure_reason | varchar(20) | NULL; CHECK in (closed, not_ours, moved_to_intake); CHECK `ck_notice_closure ((status = 'closed') = (closure_reason IS NOT NULL))` |
| closure_note | text | NULL |
| closed_at | timestamptz | NULL; stamped once |
| closed_by_user_id | varchar(36) | FK user.id; idx |
| received_via | varchar(20) | NULL; CHECK in (courier, process_server, post, email, hand, other) |
| received_on, served_on, notice_date | date | NULL |
| subject | varchar(300) | NULL |
| summary | text | NULL |
| counterparty_name | varchar(300) | NULL |
| category_id | varchar(36) | FK notice_category.id ON DELETE RESTRICT; idx |
| legal_entity_id | varchar(36) | FK legal_entity.id ON DELETE RESTRICT; idx |
| court_name | varchar(300) | NULL |
| court_level | varchar(10) | NULL; CHECK in (SC, HC, DC, TRIBUNAL) |
| case_number | varchar(120) | NULL; idx (org_id, case_number) |
| case_type | varchar(120) | NULL |
| case_year | integer | NULL |
| printed_cnr | varchar(32) | NULL; idx (org_id, printed_cnr) |
| parties | json | NOT NULL server_default '[]' (list of `{name, role}`) |
| court_case_id | varchar(36) | FK court_case.id ON DELETE SET NULL; idx |
| court_match_state | varchar(20) | NOT NULL default 'none'; CHECK in (none, queued, waiting_refresh, linked, needs_confirmation, left_unlinked, unavailable); idx (org_id, court_match_state) |
| court_match_method | varchar(30) | NULL; CHECK in (cnr_verified, case_number_match, single_name_match, confirmed_by_person) |
| court_match_reason | text | NULL (plain sentence) |
| court_match_queued_at | timestamptz | NULL |
| court_match_attempts | integer | NOT NULL default 0 |
| court_linked_by_user_id | varchar(36) | FK user.id; idx |
| court_linked_at | timestamptz | NULL |
| priority | varchar(20) | NULL; CHECK in (Critical, High, Medium, Low) |
| priority_set_by | varchar(10) | NULL; CHECK in (person, rule) |
| team_id | varchar(36) | FK intake_team.id ON DELETE SET NULL; idx |
| owner_user_id | varchar(36) | FK user.id; idx |
| routing_rule_id | varchar(36) | FK notice_routing_rule.id ON DELETE SET NULL; idx |
| routed_via | varchar(20) | NULL; CHECK in (rotation, team_lead, default_team, default_team_lead, none) |
| routed_at | timestamptz | NULL |
| ack_limit_minutes | integer | NULL |
| ack_due_at | timestamptz | NULL; partial idx `ix_notice_ack_pending (org_id, ack_due_at) WHERE acknowledged_at IS NULL` |
| acknowledged_at | timestamptz | NULL |
| acknowledged_by_user_id | varchar(36) | FK user.id; idx |
| acknowledged_channel | varchar(10) | NULL; CHECK in (web, api) |
| ack_reminded_at, ack_escalated_at | timestamptz | NULL |
| review_state | varchar(20) | NOT NULL; CHECK in (reading, matching, needs_review, passed, reviewed, not_applicable); idx (org_id, review_state) |
| failed_checks | json | NOT NULL server_default '[]' |
| review_reason | text | NULL |
| reviewed_by_user_id | varchar(36) | FK user.id; idx |
| reviewed_at | timestamptz | NULL |
| reading | json | NULL (`NoticeReading` minus nothing — stored as returned by the agent + meta) |
| deadline_facts | json | NULL (`DeadlineFacts` currently applied) |
| draft_reply | text | NULL |
| draft_reply_at | timestamptz | NULL |
| draft_reply_generated | boolean | NULL |
| response_summary | text | NULL |
| responded_on | date | NULL |
| responded_at | timestamptz | NULL |
| responded_by_user_id | varchar(36) | FK user.id; idx |
| intake_request_id | varchar(36) | FK intake_request.id ON DELETE SET NULL; idx |
| possible_duplicate_of_id | varchar(36) | FK notice.id ON DELETE SET NULL; idx |
| deleted_at, deleted_by_user_id, legal_hold | (SoftDeleteMixin) | legal_hold NOT NULL default false |
| created_by_user_id, updated_by_user_id, created_at, updated_at | mixins | — |

Extra index: `ix_notice_org_status (org_id, status)`.

#### `notice_document` (model `NoticeDocument`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| notice_id | varchar(36) | NOT NULL FK notice.id ON DELETE RESTRICT; idx |
| storage_object_id | varchar(36) | NOT NULL FK storage_object.id ON DELETE RESTRICT; idx |
| filename | varchar(500) | NOT NULL |
| mime_type | varchar(255) | NOT NULL (sniffed, canonical) |
| size_bytes | integer | NOT NULL |
| sha256 | varchar(64) | NOT NULL; idx `ix_notice_document_org_sha (org_id, sha256)` |
| role | varchar(20) | NOT NULL; CHECK in (original, email_body, attachment) |
| text_status | varchar(10) | NOT NULL default 'pending'; CHECK in (pending, done, failed) |
| extracted_text | text | NULL (NUL stripped, ≤ 200,000 chars) |
| extraction_method | varchar(40) | NULL |
| extraction_quality | double precision | NULL |
| ocr_used | boolean | NOT NULL default false |
| actor + timestamps | mixins | — |

GIN index `ix_notice_document_fts ON notice_document USING gin (to_tsvector('english', left(coalesce(extracted_text, ''), 200000)))` — the query must use the identical expression.

#### `notice_event` (model `NoticeEvent`, append-only)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| notice_id | varchar(36) | NOT NULL FK notice.id ON DELETE RESTRICT |
| kind | varchar(40) | NOT NULL |
| body | text | NOT NULL |
| actor_user_id | varchar(36) | NULL (system) FK user.id; idx |
| data | json | NULL (`{before, after, ...}`) |
| actor + timestamps | mixins | idx `ix_notice_event_notice_created (notice_id, created_at)` |

#### `notice_deadline` (model `NoticeDeadline`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| notice_id | varchar(36) | NOT NULL FK notice.id ON DELETE RESTRICT; idx |
| kind | varchar(10) | NOT NULL; CHECK in (notice, hearing, order, person) |
| title | varchar(300) | NULL (what is due; person deadlines) |
| due_date | date | NOT NULL |
| source_kind | varchar(20) | NOT NULL; CHECK in (notice_wording, order_wording, court_record, person) |
| source_label | varchar(500) | NOT NULL; CHECK `ck_notice_deadline_label (length(btrim(source_label)) > 0)` |
| source_quote | text | NULL |
| formula | text | NULL |
| facts | json | NULL |
| anchor_kind | varchar(20) | NULL; CHECK in (notice_date, receipt, service, order_date, explicit) |
| anchor_date | date | NULL |
| court_case_id | varchar(36) | FK court_case.id ON DELETE SET NULL; idx |
| court_order_id | varchar(36) | FK court_case_order.id ON DELETE SET NULL; idx |
| provider_updated_at, fetched_at | timestamptz | NULL |
| entered_by_user_id | varchar(36) | FK user.id; idx |
| needs_confirmation | boolean | NOT NULL default false |
| confirmed_by_user_id | varchar(36) | FK user.id; idx |
| confirmed_at | timestamptz | NULL |
| superseded_by_id | varchar(36) | FK notice_deadline.id ON DELETE SET NULL; idx |
| superseded_at | timestamptz | NULL |
| cancelled_at | timestamptz | NULL |
| cancelled_by_user_id | varchar(36) | FK user.id; idx |
| cancel_reason | text | NULL |
| last_reminder_stage | varchar(10) | NULL; CHECK in (t7, t3, due, overdue) |
| last_reminder_at | timestamptz | NULL |
| actor + timestamps | mixins | — |

CHECK `ck_notice_deadline_confirmer (source_kind NOT IN ('notice_wording','order_wording') OR needs_confirmation OR confirmed_by_user_id IS NOT NULL)` (SC-002 at the DB level).
Partial idx `ix_notice_deadline_active (org_id, due_date) WHERE superseded_at IS NULL AND cancelled_at IS NULL`.

#### `notice_category` (model `NoticeCategory`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| key | varchar(60) | NOT NULL; UNIQUE `uq_notice_category_org_key (org_id, key)` |
| name | varchar(120) | NOT NULL; UNIQUE index `uq_notice_category_org_name (org_id, lower(name))` |
| description | varchar(500) | NULL |
| active | boolean | NOT NULL default true |
| sort_order | integer | NOT NULL default 100 |
| actor + timestamps | mixins | — |

Seeded per org lazily by `admin.ensure_default_categories(db, org_id)` (called by
category list, routing, reading) — same approach as `ensure_default_teams`. Seed keys
(in order): demand, cease_and_desist, breach, termination, statutory, recovery,
infringement, civil_lawsuit, employment_claim, consumer_complaint, subpoena,
court_summons, tribunal_notice, wage_garnishment, tax_levy, cheque_dishonour,
regulatory_notice, other.

#### `notice_routing_rule` (model `NoticeRoutingRule`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| name | varchar(120) | NOT NULL |
| cond_category_id | varchar(36) | NULL FK notice_category.id ON DELETE RESTRICT; idx |
| cond_legal_entity_id | varchar(36) | NULL FK legal_entity.id ON DELETE RESTRICT; idx |
| cond_court_level | varchar(10) | NULL; CHECK in (SC, HC, DC, TRIBUNAL) |
| cond_priority | varchar(20) | NULL; CHECK in (Critical, High, Medium, Low) |
| team_id | varchar(36) | NOT NULL FK intake_team.id ON DELETE RESTRICT; idx |
| ack_limit_minutes | integer | NOT NULL; CHECK 15..43200 |
| priority | varchar(20) | NOT NULL; CHECK in (Critical, High, Medium, Low) |
| sort_order | integer | NOT NULL default 100 |
| active | boolean | NOT NULL default true |
| actor + timestamps | mixins | idx (org_id, active, sort_order) |

#### `notice_court_fact` (model `NoticeCourtFact`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| notice_id | varchar(36) | NOT NULL FK notice.id ON DELETE RESTRICT; idx |
| field | varchar(30) | NOT NULL; CHECK in (next_hearing_date, status, stage, order) |
| value | json | NOT NULL (date string / text / `{order_date, description}`) |
| entered_by_user_id | varchar(36) | NOT NULL FK user.id; idx |
| entered_at | timestamptz | NOT NULL |
| replaced_at | timestamptz | NULL |
| replaced_by_run_id | varchar(36) | FK court_sync_run.id ON DELETE SET NULL; idx |
| timestamps | mixins | partial UNIQUE `uq_notice_court_fact_active (notice_id, field) WHERE replaced_at IS NULL AND field <> 'order'` |

#### `court_case` (model `CourtCase`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| provider | varchar(30) | NOT NULL default 'ecourtsindia' |
| provider_case_id | varchar(32) | NOT NULL; UNIQUE `uq_court_case_org_provider_id (org_id, provider, provider_case_id)` |
| is_official_cnr | boolean | NOT NULL |
| court_level | varchar(10) | NULL; CHECK in (SC, HC, DC, TRIBUNAL) |
| court_name | varchar(300) | NULL |
| court_code | varchar(60) | NULL |
| case_number, case_type | varchar(120) | NULL |
| filing_year | integer | NULL |
| filing_date | date | NULL |
| title | varchar(500) | NULL |
| status, stage, disposal_type | varchar(200) | NULL |
| next_hearing_date, last_hearing_date, decision_date | date | NULL; idx (org_id, next_hearing_date) |
| judges, parties, advocates | json | NOT NULL server_default '[]' |
| court_number | varchar(60) | NULL |
| record | json | NULL (last good normalized `ProviderCase` dump; never overwritten by a failed check) |
| provider_updated_at, last_checked_at, last_success_at | timestamptz | NULL |
| sync_state | varchar(20) | NOT NULL default 'not_verified'; CHECK in (not_verified, ok, stale, failing); idx (org_id, sync_state) |
| consecutive_failures | integer | NOT NULL default 0 |
| last_error_code | varchar(40) | NULL |
| check_frequency | varchar(10) | NOT NULL default 'daily'; CHECK in (daily, weekly, stopped) |
| disposed_on | date | NULL |
| final_checks_done | integer | NOT NULL default 0; CHECK 0..2 |
| stopped_reason | varchar(40) | NULL; CHECK in (disposed, no_open_notices) |
| actor + timestamps | mixins | — |

#### `court_case_order` (model `CourtCaseOrder`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| court_case_id | varchar(36) | NOT NULL FK court_case.id ON DELETE RESTRICT; idx |
| provider_order_ref | varchar(200) | NOT NULL; UNIQUE `uq_court_case_order_ref (court_case_id, provider_order_ref)` |
| kind | varchar(10) | NOT NULL; CHECK in (interim, judgment) |
| order_date | date | NULL |
| description | text | NULL |
| first_seen_run_id | varchar(36) | FK court_sync_run.id ON DELETE SET NULL; idx |
| baseline | boolean | NOT NULL default false (orders present when the case was first linked: no fetch, no alert) |
| text_state | varchar(12) | NOT NULL default 'pending'; CHECK in (pending, fetched, unavailable, skipped) |
| text | text | NULL |
| text_fetched_at | timestamptz | NULL |
| deadline_state | varchar(12) | NOT NULL default 'pending'; CHECK in (pending, read, none_found, failed, no_text, skipped) |
| timestamps | mixins | — |

#### `court_sync_run` (model `CourtSyncRun`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| court_case_id | varchar(36) | NOT NULL FK court_case.id ON DELETE RESTRICT; idx (court_case_id, queued_at) |
| trigger | varchar(15) | NOT NULL; CHECK in (schedule, manual, match, final_check, link) |
| status | varchar(12) | NOT NULL; CHECK in (queued, refreshing, reading, done, failed) |
| result | varchar(10) | NULL; CHECK in (updated, unchanged, failed) |
| error_code | varchar(40) | NULL |
| error_message | text | NULL (plain sentence) |
| requested_by_user_id | varchar(36) | FK user.id; partial idx `ix_court_sync_run_manual (requested_by_user_id, queued_at) WHERE trigger = 'manual'` |
| queued_at | timestamptz | NOT NULL |
| started_at, refresh_requested_at, finished_at | timestamptz | NULL |
| cost_inr | numeric(12,4) | NOT NULL default 0 |
| fields_changed | json | NOT NULL server_default '[]' |
| refetch_requested | boolean | NOT NULL default false |
| timestamps | mixins | partial UNIQUE `uq_court_sync_run_active (court_case_id) WHERE status IN ('queued','refreshing','reading')` |

#### `court_case_change` (model `CourtCaseChange`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| court_case_id | varchar(36) | NOT NULL FK court_case.id ON DELETE RESTRICT; idx (court_case_id, created_at) |
| sync_run_id | varchar(36) | NULL FK court_sync_run.id ON DELETE SET NULL; idx |
| field | varchar(80) | NOT NULL |
| old_value, new_value | json | NULL |
| source | varchar(15) | NOT NULL; CHECK in (court_record, person) |
| changed_by_user_id | varchar(36) | NULL FK user.id; idx |
| provider_updated_at | timestamptz | NULL |
| fetched_at | timestamptz | NOT NULL |
| alert_kind | varchar(20) | NULL; CHECK in (hearing, order, status, stage) |
| alerted_at | timestamptz | NULL |
| timestamps | mixins | — |

#### `court_case_candidate` (model `CourtCaseCandidate`)

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| purpose | varchar(10) | NOT NULL; CHECK in (match, discovery); CHECK `ck_candidate_notice ((purpose = 'match') = (notice_id IS NOT NULL))` |
| notice_id | varchar(36) | NULL FK notice.id ON DELETE RESTRICT; idx |
| legal_entity_id | varchar(36) | NULL FK legal_entity.id ON DELETE RESTRICT; idx |
| provider_case_id | varchar(32) | NOT NULL |
| court_level | varchar(10) | NULL; CHECK in (SC, HC, DC, TRIBUNAL) |
| court_name | varchar(300) | NULL |
| case_number, case_type | varchar(120) | NULL |
| filing_year | integer | NULL |
| filing_date | date | NULL |
| parties | json | NOT NULL server_default '[]' |
| matched_name | varchar(300) | NULL (our name/alias that matched) |
| matched_party | varchar(300) | NULL (the party text it matched) |
| similar_name | boolean | NOT NULL default false |
| status | varchar(12) | NOT NULL default 'pending'; CHECK in (pending, linked, accepted, dismissed, superseded) |
| decided_by_user_id | varchar(36) | FK user.id; idx |
| decided_at | timestamptz | NULL |
| created_notice_id | varchar(36) | FK notice.id ON DELETE SET NULL; idx |
| actor + timestamps | mixins | idx (org_id, purpose, status) |

Partial UNIQUE `uq_candidate_discovery (org_id, provider_case_id) WHERE purpose = 'discovery'` (a dismissed case can never be inserted again, FR-092);
partial UNIQUE `uq_candidate_match (notice_id, provider_case_id) WHERE purpose = 'match'`.

#### `court_provider_call` (model `CourtProviderCall`; no ActorTrackedMixin) — spend ledger + rate counter

| Column | Type | Constraints |
|---|---|---|
| id, org_id | varchar(36) | PK; idx |
| endpoint | varchar(30) | NOT NULL; CHECK in (case, refresh, bulk_refresh, bulk_refresh_status, search, order, refund) |
| purpose | varchar(20) | NOT NULL; CHECK in (match, schedule, manual, final_check, link, discovery, order_text, provider_check) |
| court_case_id | varchar(36) | NULL FK court_case.id ON DELETE SET NULL; idx |
| sync_run_id | varchar(36) | NULL FK court_sync_run.id ON DELETE SET NULL; idx |
| notice_id | varchar(36) | NULL FK notice.id ON DELETE SET NULL; idx |
| units | integer | NOT NULL default 1 (CNRs in a bulk call) |
| http_status | integer | NULL |
| error_code | varchar(40) | NULL |
| billed | boolean | NOT NULL |
| cost_inr | numeric(12,4) | NOT NULL default 0 (negative on `refund`) |
| called_at | timestamptz | NOT NULL; idx `ix_court_provider_call_org_called (org_id, called_at)` |
| timestamps | mixins | — |

#### Changed existing tables

| Table | Column | Type | Constraints |
|---|---|---|---|
| legal_entity | aliases | json | NOT NULL server_default '[]' |
| intake_team_member | is_lead | boolean | NOT NULL server_default false; partial UNIQUE `uq_intake_team_member_lead (team_id) WHERE is_lead` |

#### Settings rows (existing `admin_setting` table, `is_secret=false`)

| key | value shape |
|---|---|
| `notices.court_settings` | `{"monthly_budget_inr": float|null, "alert_thresholds_pct": [80, 100]}` (absent row = defaults) |
| `notices.court_provider_state` | `{"blocked": "auth"|null, "blocked_key_fingerprint": str|null, "last_checked_at": iso|null, "last_ok_at": iso|null, "last_error_code": str|null, "out_of_credits_since": iso|null}` |
| `notices.court_sync_gate` | `{"enabled": bool, "mode": "live"|"mock"|"off", "observed_at": iso}` |

#### Migrations

1. **`0084_notice_court_sync`** (22 chars) — `down_revision = "0083_teams_bot"` (verified single
   head). Upgrade: `DROP TABLE notice_event, notice_document, notice` (keep
   `notice_ref_seq`); create in FK order `notice_category`, `notice_routing_rule`,
   `court_case`, `court_sync_run`, `court_case_order`, `court_case_change`, `notice`,
   `notice_document`, `notice_event`, `notice_deadline`, `notice_court_fact`,
   `court_case_candidate`, `court_provider_call` with every index/constraint above; add
   `legal_entity.aliases`, `intake_team_member.is_lead` + `uq_intake_team_member_lead`.
   Downgrade: drop the 13 tables in reverse order, drop the two columns and the index,
   and recreate the three old notice tables exactly as they stood at 0083 (columns from
   0032 + 0034 + 0035 + 0072, their indexes) — empty; data is not restored (documented
   in the docstring). The sequence is untouched both ways. No pgvector use.
2. **`0085_notice_assigned_perm`** (25 chars) — `down_revision = "0084_notice_court_sync"`.
   Data only, guarded by `context.is_offline_mode()` like 0045, with literal SQL (no app
   imports): insert `permission(value='notice:assigned')` if missing; grant it to every
   role named `admin`, `member`, `legal_reviewer`, `approver` (`ON CONFLICT DO
   NOTHING`); for screens `notices` and `notice_detail`, insert a root-level
   (`org_unit_id IS NULL`) `role_screen_access` row at action level `VIEW` for each role
   holding `notice:assigned` that has no live root-level row for that screen.
   Downgrade: delete those `VIEW` rows for roles that do not hold `notice:read`, the
   `role_permission` rows for `notice:assigned`, and the permission row.

Migrations run strictly in sequence (one db-engineer task each, the second depending
on the first). Run `make test-db` after both.

### Frontend TypeScript models (added to src/lib/types.ts)

Replaces the whole "Notice register" block (`NoticeDirection` … `NoticeExtraction`).

```ts
// ---- Legal notices + court sync (spec 018) ------------------------------
export type NoticeDirection = "received" | "sent";
export type NoticeStatus = "draft" | "open" | "acknowledged" | "responded" | "escalated" | "closed";
export type NoticeClosureReason = "closed" | "not_ours" | "moved_to_intake";
export type NoticeSource = "upload" | "email" | "discovery" | "outgoing";
export type NoticeReceivedVia = "courier" | "process_server" | "post" | "email" | "hand" | "other";
export type NoticePriority = "Critical" | "High" | "Medium" | "Low";
export type NoticeReviewState = "reading" | "matching" | "needs_review" | "passed" | "reviewed" | "not_applicable";
export type NoticeCheckKey = "reading" | "entity" | "category" | "deadline" | "court_case";
export type NoticeTab = "open" | "needs_review" | "confirm_match" | "closed" | "all";
export type CourtLevel = "SC" | "HC" | "DC" | "TRIBUNAL";
export type CourtMatchState =
  | "none" | "queued" | "waiting_refresh" | "linked" | "needs_confirmation" | "left_unlinked" | "unavailable";
export type CourtMatchMethod = "cnr_verified" | "case_number_match" | "single_name_match" | "confirmed_by_person";
export type CourtSyncState = "not_verified" | "ok" | "stale" | "failing";
export type CourtCheckFrequency = "daily" | "weekly" | "stopped";
export type NoticeDeadlineKind = "notice" | "hearing" | "order" | "person";
export type NoticeDeadlineSourceKind = "notice_wording" | "order_wording" | "court_record" | "person";
export type NoticeDeadlineState = "active" | "superseded" | "cancelled";
export type NoticeReminderStage = "t7" | "t3" | "due" | "overdue";
export type AiConfidence = "high" | "medium" | "low";
export type CourtPartyRole =
  | "petitioner" | "respondent" | "complainant" | "accused" | "applicant" | "appellant" | "other";
export type NoticeAction =
  | "edit" | "attach_document" | "review" | "read_again" | "acknowledge" | "reassign" | "draft_reply"
  | "record_response" | "escalate" | "not_ours" | "move_to_intake" | "close" | "mark_sent"
  | "add_deadline" | "confirm_deadline" | "clear_duplicate" | "link_case" | "refresh_court"
  | "enter_court_facts" | "legal_hold" | "delete";
export type CourtValueLabel = "court_record" | "entered_by" | "not_verified";
export type CourtRunTrigger = "schedule" | "manual" | "match" | "final_check" | "link";
export type CourtRunStatus = "queued" | "refreshing" | "reading" | "done" | "failed";
export type CourtErrorCode =
  | "CASE_NOT_FOUND" | "OUT_OF_CREDITS" | "RATE_LIMITED" | "AUTH_FAILED" | "PROVIDER_DOWN"
  | "REFRESH_TIMEOUT" | "FORMAT_CHANGED" | "GATE_CLOSED" | "BLOCKED";
export type CourtSpendPurpose =
  | "match" | "schedule" | "manual" | "final_check" | "link" | "discovery" | "order_text" | "provider_check";

export interface NamedRef { id: ID; name: string }
export interface NoticeRefLink { id: ID; ref: string }
export interface CourtParty { name: string; role: CourtPartyRole }

export interface NoticeCategory {
  id: ID; key: string; name: string; description: string | null; active: boolean; sort_order: number /* int */;
}
export interface NoticeCategoryRef { id: ID; key: string; name: string; active: boolean }

export interface NoticeDeadlineSummary {
  id: ID; kind: NoticeDeadlineKind; due_date: ISODate; source_label: string;
  needs_confirmation: boolean; days_to_due: number /* int, negative = overdue */;
}
export interface NoticeCourtSummary {
  court_case_id: ID; provider_case_id: string; court_level: CourtLevel | null; status: string | null;
  sync_state: CourtSyncState; next_hearing_date: ISODate | null; last_success_at: ISODateTime | null;
}
export interface NoticeRow {
  id: ID; ref: string; direction: NoticeDirection; status: NoticeStatus;
  closure_reason: NoticeClosureReason | null; subject: string | null;
  legal_entity: NamedRef | null; category: NoticeCategoryRef | null;
  owner: NamedRef | null; team: NamedRef | null; priority: NoticePriority | null;
  received_on: ISODate | null; created_at: ISODateTime;
  next_deadline: NoticeDeadlineSummary | null;
  court: NoticeCourtSummary | null; court_match_state: CourtMatchState;
  acknowledged: boolean; acknowledged_at: ISODateTime | null;
  /** Minutes since assignment while unacknowledged (open, not responded/closed); else null. */
  waiting_minutes: number | null /* int */;
  review_state: NoticeReviewState; failed_checks: NoticeCheckKey[];
  possible_duplicate_of: NoticeRefLink | null;
}
export interface NoticeListResponse { items: NoticeRow[]; total: number; page: number; page_size: number }
export interface NoticeListParams {
  tab?: NoticeTab; q?: string; legal_entity_id?: ID; category_id?: ID; team_id?: ID; owner_user_id?: ID;
  status?: NoticeStatus; priority?: NoticePriority; direction?: NoticeDirection; court_level?: CourtLevel;
  court?: string; case_number?: string; received_from?: ISODate; received_to?: ISODate;
  deadline_from?: ISODate; deadline_to?: ISODate; unacknowledged?: boolean; page?: number; page_size?: number;
}
export interface NoticeViewer { can_see_all: boolean; can_create: boolean; can_update: boolean; is_admin: boolean }
export interface NoticeSummary {
  viewer: NoticeViewer;
  /** Queue counts are null when the viewer lacks notice:read. */
  tabs: { open: number; needs_review: number | null; confirm_match: number | null;
          possible_cases: number | null; closed: number };
  overdue: number; due_this_week: number; unacknowledged: number; unconfirmed_deadlines: number;
}

export interface AiSuggestion<T> { value: T | null; confidence: AiConfidence }
export interface NoticeDeadlineFacts {
  stated: boolean; explicit_date: ISODate | null; period_count: number | null /* int */;
  period_unit: "days" | "business_days" | "weeks" | "months" | null; clear_days: boolean;
  runs_from: "notice_date" | "receipt" | "service" | "order_date" | "other" | null;
  runs_from_text: string | null; quote: string | null;
}
export interface NoticeReading {
  status: "pending" | "done" | "failed" | "not_applicable";
  failure_reason: string | null; prompt_version: string | null; read_at: ISODateTime | null;
  category_key: AiSuggestion<string>; addressed_to: AiSuggestion<string>;
  counterparty_name: AiSuggestion<string>; court_name: AiSuggestion<string>;
  court_level: AiSuggestion<CourtLevel>; case_number: AiSuggestion<string>; case_type: AiSuggestion<string>;
  case_year: AiSuggestion<number>; printed_cnr: AiSuggestion<string>; parties: AiSuggestion<CourtParty[]>;
  notice_date: AiSuggestion<ISODate>; received_or_served_date: AiSuggestion<ISODate>;
  summary: AiSuggestion<string>; urgency: AiSuggestion<NoticePriority>;
  deadline: { facts: NoticeDeadlineFacts | null; confidence: AiConfidence };
}
export interface NoticeCheckResult { key: NoticeCheckKey; passed: boolean; detail: string }
export interface NoticeReview {
  state: NoticeReviewState; checks: NoticeCheckResult[]; reason: string | null;
  reviewed_by: NamedRef | null; reviewed_at: ISODateTime | null;
}
export interface NoticeDocument {
  id: ID; filename: string; mime_type: string; size_bytes: number /* int */; sha256: string;
  role: "original" | "email_body" | "attachment"; text_status: "pending" | "done" | "failed";
  extraction_method: string | null; extraction_quality: number | null; ocr_used: boolean;
  created_at: ISODateTime;
}
export interface NoticeDeadline {
  id: ID; kind: NoticeDeadlineKind; state: NoticeDeadlineState; title: string | null; due_date: ISODate;
  source_kind: NoticeDeadlineSourceKind; source_label: string; source_quote: string | null; formula: string | null;
  needs_confirmation: boolean; confirmed_by: NamedRef | null; confirmed_at: ISODateTime | null;
  entered_by: NamedRef | null; court_case_id: ID | null; court_order_id: ID | null;
  superseded_by_id: ID | null; superseded_at: ISODateTime | null;
  cancelled_at: ISODateTime | null; cancel_reason: string | null;
  last_reminder_stage: NoticeReminderStage | null; last_reminder_at: ISODateTime | null;
  days_to_due: number /* int */; created_at: ISODateTime;
}
export interface NoticeEvent {
  id: ID; kind: string; body: string; actor: NamedRef | null;
  data: Record<string, unknown> | null; created_at: ISODateTime;
}
export interface NoticeAck {
  due_at: ISODateTime | null; limit_minutes: number | null /* int */;
  acknowledged_at: ISODateTime | null; acknowledged_by: NamedRef | null; channel: "web" | "api" | null;
  reminded_at: ISODateTime | null; escalated_at: ISODateTime | null;
}
export interface NoticeRouting {
  rule: NamedRef | null; routed_at: ISODateTime | null;
  via: "rotation" | "team_lead" | "default_team" | "default_team_lead" | "none" | null;
}
export interface NoticeCourtReference {
  court_name: string | null; court_level: CourtLevel | null; case_number: string | null;
  case_type: string | null; case_year: number | null /* int */; printed_cnr: string | null;
}
export interface NoticeDetail extends NoticeRow {
  source: NoticeSource; received_via: NoticeReceivedVia | null; served_on: ISODate | null;
  notice_date: ISODate | null; summary: string | null; counterparty_name: string | null;
  parties: CourtParty[]; court_reference: NoticeCourtReference;
  court_match_method: CourtMatchMethod | null; deadline_facts: NoticeDeadlineFacts | null;
  reading: NoticeReading | null; review: NoticeReview;
  documents: NoticeDocument[];
  /** Every deadline row incl. superseded/cancelled (history); active first, by due_date. */
  deadlines: NoticeDeadline[];
  events: NoticeEvent[];
  ack: NoticeAck; routing: NoticeRouting; priority_set_by: "person" | "rule" | null;
  draft_reply: string | null; draft_reply_at: ISODateTime | null; draft_reply_generated: boolean | null;
  response_summary: string | null; responded_on: ISODate | null; responded_by: NamedRef | null;
  intake_request: NoticeRefLink | null;
  closed_at: ISODateTime | null; closed_by: NamedRef | null; closure_note: string | null;
  legal_hold: boolean;
  /** Server-computed: actions valid for this state AND this viewer (FR-099). */
  allowed_actions: NoticeAction[];
}
export interface DeadlinePreview { due: ISODate | null; formula: string | null; reason: string | null; needs_person: boolean }
export interface NoticeAssignees {
  users: { id: ID; name: string; teams: NamedRef[] }[];
  teams: NamedRef[];
}

export interface NoticeRoutingRule {
  id: ID; name: string; category: NoticeCategoryRef | null; legal_entity: NamedRef | null;
  court_level: CourtLevel | null; match_priority: NoticePriority | null; team: NamedRef;
  ack_limit_minutes: number /* int */; priority: NoticePriority; sort_order: number /* int */;
  active: boolean; specificity: number /* int, count of set conditions */;
  created_at: ISODateTime; updated_at: ISODateTime;
}

export interface NoticeReportItem {
  notice_id: ID; ref: string; subject: string | null; owner: NamedRef | null; team: NamedRef | null;
  deadline_id: ID | null; kind: NoticeDeadlineKind | null; due_date: ISODate | null;
  source_label: string | null; waiting_minutes: number | null /* int */;
}
export interface NoticeReports {
  generated_at: ISODateTime;
  open_by_team_owner: { team: NamedRef | null; owner: NamedRef | null; open: number }[];
  overdue: NoticeReportItem[];
  due_this_week: NoticeReportItem[];
  upcoming_hearings: NoticeReportItem[];            // hearing deadlines in the next 30 days
  time_to_acknowledge: { count: number; median_hours: number | null; average_hours: number | null };
  time_to_respond: { count: number; median_days: number | null; average_days: number | null };
  not_acknowledged: NoticeReportItem[];
  stale_or_failing_cases: {
    court_case_id: ID; provider_case_id: string; sync_state: CourtSyncState;
    last_success_at: ISODateTime | null; notices: NoticeRefLink[];
  }[];
  not_ours_by_entity: { legal_entity: NamedRef | null; count: number }[];
  /** null unless the viewer is an administrator (spend is not notice-scoped). */
  spend_by_month: { month: string /* YYYY-MM */; calls: number; cost_inr: number }[] | null;
}

// ---- court record --------------------------------------------------------
export interface CourtValue<T> {
  value: T | null;
  label: CourtValueLabel;
  /** Exact text to show: "Court record (via eCourtsIndia)" | "Entered by <name>" | "Not verified". */
  label_text: string;
  /** False when the verified record lacks this field → show "not available from source". */
  available: boolean;
  provider_updated_at: ISODateTime | null; checked_at: ISODateTime | null;
  entered_by: NamedRef | null; entered_at: ISODateTime | null;
}
export interface CourtCase {
  id: ID; provider_case_id: string; is_official_cnr: boolean; court_level: CourtLevel | null;
  court_name: string | null; case_number: string | null; case_type: string | null;
  filing_year: number | null /* int */; title: string | null; sync_state: CourtSyncState;
  check_frequency: CourtCheckFrequency; last_checked_at: ISODateTime | null; last_success_at: ISODateTime | null;
  provider_updated_at: ISODateTime | null; consecutive_failures: number /* int */; disposed_on: ISODate | null;
}
export interface CourtHearing { date: ISODate; purpose: string | null; judge: string | null }
export interface CourtOrder {
  id: ID; kind: "interim" | "judgment"; order_date: ISODate | null; description: string | null;
  text_state: "pending" | "fetched" | "unavailable" | "skipped";
  deadline_state: "pending" | "read" | "none_found" | "failed" | "no_text" | "skipped";
}
export interface CourtChange {
  id: ID; field: string; old_value: unknown; new_value: unknown; source: "court_record" | "person";
  changed_by: NamedRef | null; provider_updated_at: ISODateTime | null; fetched_at: ISODateTime;
  alerted: boolean; sync_run_id: ID | null; created_at: ISODateTime;
}
export interface CourtRun {
  id: ID; trigger: CourtRunTrigger; status: CourtRunStatus; result: "updated" | "unchanged" | "failed" | null;
  error_code: CourtErrorCode | null; error_message: string | null; requested_by: NamedRef | null;
  queued_at: ISODateTime; started_at: ISODateTime | null; finished_at: ISODateTime | null;
  cost_inr: number; fields_changed: string[];
}
export interface NoticeCourtFact {
  id: ID; field: "next_hearing_date" | "status" | "stage" | "order"; value: unknown;
  entered_by: NamedRef; entered_at: ISODateTime; replaced_at: ISODateTime | null;
}
export interface CourtCandidate {
  id: ID; purpose: "match" | "discovery"; notice_id: ID | null; legal_entity: NamedRef | null;
  provider_case_id: string; court_level: CourtLevel | null; court_name: string | null;
  case_number: string | null; case_type: string | null; filing_year: number | null /* int */;
  filing_date: ISODate | null; parties: CourtParty[]; matched_name: string | null;
  matched_party: string | null; similar_name: boolean;
  status: "pending" | "linked" | "accepted" | "dismissed" | "superseded";
  decided_by: NamedRef | null; decided_at: ISODateTime | null; created_notice_id: ID | null;
  created_at: ISODateTime;
}
export interface CourtGate { enabled: boolean; mode: "live" | "mock" | "off" }
export interface CourtPanel {
  notice_id: ID; gate: CourtGate;
  match: { state: CourtMatchState; method: CourtMatchMethod | null; linked_by: NamedRef | null;
           linked_at: ISODateTime | null; reason: string | null };
  case: CourtCase | null;
  values: {
    status: CourtValue<string>; stage: CourtValue<string>;
    next_hearing_date: CourtValue<ISODate>; last_hearing_date: CourtValue<ISODate>;
    decision_date: CourtValue<ISODate>; disposal_type: CourtValue<string>;
    judges: CourtValue<string[]>; court_number: CourtValue<string>;
    parties: CourtValue<CourtParty[]>; advocates: CourtValue<string[]>;
    /** null = the record has no service details; the UI shows nothing (FR-062). */
    service_details: CourtValue<string[]> | null;
  };
  hearings: CourtHearing[];
  orders: CourtOrder[];
  recent_changes: CourtChange[];          // newest 20
  manual_facts: NoticeCourtFact[];        // active first, then replaced (history)
  last_run: CourtRun | null;
  official_portal_url: string;
  refresh: { allowed: boolean; remaining_this_hour: number; next_allowed_at: ISODateTime | null };
  /** Match candidates; [] unless the viewer holds notice:read. */
  candidates: CourtCandidate[];
}
export interface CourtHistory {
  runs: CourtRun[]; changes: CourtChange[]; total_runs: number; total_changes: number;
  page: number; page_size: number;
}
export interface CourtRefreshResponse {
  outcome: "queued" | "gate_closed" | "already_running";
  message: string; run: CourtRun | null; remaining_this_hour: number; next_allowed_at: ISODateTime | null;
}
export interface PossibleCasesResponse { items: CourtCandidate[]; total: number; page: number; page_size: number }
export interface CourtProviderStatus {
  configured: boolean; key_valid: boolean | null; blocked: "auth" | null;
  last_checked_at: ISODateTime | null; last_error_code: CourtErrorCode | null;
  out_of_credits_since: ISODateTime | null;
}
export interface CourtAdminOverview {
  gate: CourtGate & { environment: string; warning: string | null };
  provider: CourtProviderStatus;
  spend: {
    month: string /* YYYY-MM */; total_inr: number; budget_inr: number | null; pct_of_budget: number | null;
    by_purpose: { purpose: CourtSpendPurpose; calls: number; cost_inr: number }[];
    thresholds_pct: number[]; alerts_sent_pct: number[];
  };
  health: { ok: number; stale: number; not_verified: number; failing: number; stopped: number; total: number };
  aliases: { legal_entity_id: ID; name: string; aliases: string[]; active: boolean }[];
  settings: { monthly_budget_inr: number | null; alert_thresholds_pct: number[] };
  schedule: {
    sync_time_ist: string; discovery_time_ist: string; poll_every_minutes: number;
    daily_when: string[]; weekly_when: string; final_checks_days: number[];
    stale_days: { daily: number; weekly: number }; failures_before_not_verified: number;
    refresh_wait_minutes: number;
  };
}
```

Edits to existing interfaces:

```ts
export interface LegalEntity { /* existing fields */ aliases: string[] }
export interface IntakeTeamMember { /* existing fields */ is_lead?: boolean }
```

### Endpoint client additions (src/lib/endpoints.ts)

`noticesApi` (replaces the old object):
- `list(params: NoticeListParams = {}) → Promise<NoticeListResponse>` — GET /notices
- `summary() → Promise<NoticeSummary>` — GET /notices/summary
- `reports() → Promise<NoticeReports>` — GET /notices/reports
- `assignees() → Promise<NoticeAssignees>` — GET /notices/assignees
- `categories() → Promise<NoticeCategory[]>` — GET /notices/categories
- `upload(file: File, fields: { received_via: NoticeReceivedVia; received_on: ISODate; served_on?: ISODate }) → Promise<NoticeDetail>` — POST /notices/upload (FormData)
- `createOutgoing(payload: NoticeOutgoingCreate) → Promise<NoticeDetail>` — POST /notices/outgoing
- `previewDeadline(payload: DeadlinePreviewRequest) → Promise<DeadlinePreview>` — POST /notices/deadline-preview
- `get(id) → Promise<NoticeDetail>`; `update(id, payload: NoticePatch) → Promise<NoticeDetail>`; `remove(id) → Promise<void>`
- `attach(id, file: File) → Promise<NoticeDetail>` — POST /notices/{id}/documents
- `documentBlob(id, docId) → Promise<Blob>` — GET …/content (via `apiBlob`); `downloadDocument(id, docId, name) → Promise<void>` — GET …/content?download=true (via `apiDownload`)
- `review(id, payload: NoticeReviewSubmit)`, `readAgain(id)`, `acknowledge(id)`, `reassign(id, payload: ReassignRequest)`, `draftReply(id)`, `recordResponse(id, payload: ResponseRecord)`, `escalate(id, payload: { reason: string })`, `notOurs(id, payload: { reason: string })`, `moveToIntake(id, payload: { note?: string })`, `close(id, payload: { note?: string })`, `markSent(id, payload: { sent_on: ISODate })`, `clearDuplicate(id)`, `setLegalHold(id, payload: { on: boolean })` → all `Promise<NoticeDetail>`
- `addDeadline(id, payload: { due_date: ISODate; title: string })`, `confirmDeadline(id, deadlineId)`, `replaceDeadline(id, deadlineId, payload: { due_date: ISODate; note: string })`, `cancelDeadline(id, deadlineId, payload: { reason: string })` → `Promise<NoticeDetail>`

`courtApi`:
- `panel(noticeId) → Promise<CourtPanel>`; `history(noticeId, page = 1) → Promise<CourtHistory>`; `run(noticeId, runId) → Promise<CourtRun>`
- `refresh(noticeId) → Promise<CourtRefreshResponse>`
- `search(noticeId, payload: CourtSearchRequest) → Promise<CourtCandidate[]>`
- `link(noticeId, candidateId) → Promise<CourtPanel>`; `unlink(noticeId, note?)`, `leaveUnlinked(noticeId, note?)`, `enterFacts(noticeId, payload: CourtFactsRequest)` → `Promise<CourtPanel>`
- `possibleCases(page = 1) → Promise<PossibleCasesResponse>`; `acceptCase(candidateId) → Promise<NoticeDetail>`; `dismissCase(candidateId) → Promise<CourtCandidate>`

`noticeAdminApi`:
- `createCategory(p: NoticeCategoryCreate) → Promise<NoticeCategory>`; `updateCategory(id, p: NoticeCategoryPatch)`; `reorderCategories(ids: ID[]) → Promise<NoticeCategory[]>`
- `rules() → Promise<NoticeRoutingRule[]>`; `createRule(p)`; `updateRule(id, p)`; `reorderRules(ids) → Promise<NoticeRoutingRule[]>`
- `courtOverview() → Promise<CourtAdminOverview>`; `updateCourtSettings(p: CourtSettingsPatch) → Promise<CourtAdminOverview>`; `providerCheck() → Promise<CourtProviderStatus>`

Request payload TS types (`NoticeOutgoingCreate`, `NoticePatch`, `NoticeReviewSubmit`,
`DeadlinePreviewRequest`, `ReassignRequest`, `ResponseRecord`, `NoticeCategoryCreate`,
`NoticeCategoryPatch`, `NoticeRoutingRuleCreate`, `NoticeRoutingRulePatch`,
`CourtSearchRequest`, `CourtFactsRequest`, `CourtSettingsPatch`) are added to types.ts
as exact mirrors of the Pydantic request models above (optional fields → `?:`,
nullable → `| null`). `api.ts` gains `apiBlob(path): Promise<Blob>` (same auth/refresh
handling as `apiDownload`, returns the blob instead of saving it).

### Internal service interfaces (frozen — parallel backend tasks code against these)

```python
# app/notices/access.py
def viewer_permissions(db, user) -> set[str]                 # org_access.effective_permission_values
def viewer(db, user) -> dict                                  # NoticeViewer shape
def visible_filter(db, user) -> ColumnElement[bool]           # org + not deleted + (R or owner/team)
def get_visible_notice(db, user, notice_id: str, *, for_update: bool = False) -> Notice   # 404
def can_act(perms: set[str], user, notice: Notice) -> bool    # "notice:update" in perms or owner
def require_act(db, user, notice: Notice) -> set[str]         # 403; returns perms
def require_queue_access(db, user) -> None                    # 403 without notice:read

# app/notices/history.py — the ONLY way notice mutations are recorded
def record(db, notice: Notice, *, action: str, kind: str, body: str, actor_user_id: str | None,
           before: dict | None = None, after: dict | None = None, data: dict | None = None) -> NoticeEvent
    # writes write_audit_log(resource_type="notice") + NoticeEvent in the caller's transaction

# app/notices/registration.py
@dataclass(frozen=True)
class IncomingFile: filename: str; mime_type: str; content: bytes; role: Literal["original","email_body","attachment"]
def check_incoming_file(filename: str, mime_type: str | None, content: bytes) -> str
    # sync gate for mail attachments: empty → 422, > max_upload_size_bytes → 413,
    # validate_upload_mime (415), _scan_for_malware (422/503). Returns canonical mime.
def register_notice(db, *, org_id: str, actor_user_id: str | None, direction: str, source: str,
                    files: list[IncomingFile], received_via: str | None = None,
                    received_on: date | None = None, served_on: date | None = None,
                    source_message_id: str | None = None, fields: dict | None = None,
                    review_state: str = "reading") -> Notice
    # stores bytes (storage_service.save_bytes) + StorageObject + NoticeDocument rows,
    # flags possible_duplicate_of_id (same sha256 on a non-closed notice), records
    # notice.registered; on ANY exception after the first save: delete every stored key,
    # rollback, re-raise. Commits. Queues reading (reading.queue_reading) after commit
    # when review_state == "reading" and files are present.

# app/notices/reading.py
def queue_reading(db, notice: Notice, *, actor_user_id: str | None) -> JobRun
    # create_job(job_type="notice_reading", resource_type="notice", resource_id=notice.id,
    #   idempotency_key=f"notice_reading:{notice.id}:{attempt}") ; commit ; dispatch_job
async def run_reading_job(db, job: JobRun) -> None

# app/notices/checks.py
def normalize_entity_name(name: str) -> str                  # casefold, strip punctuation, collapse
    # spaces, suffix map limited→ltd, private→pvt, company→co, corporation→corp, incorporated→inc
@dataclass
class EntityMatch: legal_entity_id: str | None; matched_name: str | None; candidates: list[tuple[str, str]]
def match_entity(db, org_id: str, name: str | None) -> EntityMatch   # exact normalized equality vs name+aliases
def evaluate_checks(db, notice: Notice) -> list[dict]        # [{key, passed, detail}] in order entity, category, deadline, court_case (+ reading first when it failed)
def settle_review(db, notice: Notice, *, actor_user_id: str | None) -> None
    # sets failed_checks, review_state passed|needs_review, records; routes on pass; no commit

# app/notices/routing.py
def select_rule(rules: list[NoticeRoutingRule], notice: Notice) -> NoticeRoutingRule | None   # pure
def route_notice(db, notice: Notice, *, actor_user_id: str | None) -> None   # no commit; alerts owner
def assign_owner(db, notice: Notice, *, owner_user_id: str | None, team_id: str | None,
                 via: str, actor_user_id: str | None, reason: str | None = None) -> None
    # sets owner/team, resets ack (ack_due_at = now + limit), alerts, records assigned/reassigned

# app/intake/teams.py (extended, backwards compatible)
def pick_from_pool(self, *, team_id: str, exclude_user_id: str | None = None,
                   strategy: str | None = None,            # "round_robin" overrides the team's strategy
                   extra_load: Mapping[str, int] | None = None,   # added to open intake counts
                   active_users_only: bool = False) -> PoolPick | None  # skip users whose status != active
def team_lead_user_id(self, *, team_id: str) -> str | None   # active lead member whose user is active

# app/notices/deadlines.py
def count_deadline(facts: dict | None, anchors: dict[str, date | None]) -> dict
    # compute_due generalised: anchors keys notice_date | receipt | service | order_date;
    # returns {"due": date|None, "formula": str|None, "reason": str|None, "needs_person": bool,
    #          "anchor_kind": str|None, "anchor_date": date|None}
def apply_notice_deadline(db, notice: Notice, facts: dict | None, *, actor_user_id: str | None) -> NoticeDeadline | None
def recount_after_anchor_change(db, notice: Notice, *, actor_user_id: str | None) -> None   # supersede + needs_confirmation
def upsert_hearing_deadline(db, notice: Notice, *, due: date | None, source_kind: str, source_label: str,
                            court_case_id: str | None = None, provider_updated_at=None, fetched_at=None,
                            entered_by_user_id: str | None = None) -> NoticeDeadline | None
def create_order_deadline(db, notice: Notice, *, order: CourtCaseOrder, facts: dict) -> NoticeDeadline | None
def add_person_deadline / confirm_deadline / replace_deadline / cancel_deadline(db, notice, ..., actor_user_id)
def active_deadlines(notice) -> list[NoticeDeadline]; def next_deadline(notice) -> NoticeDeadline | None
def reminder_stage_for(days_to_due: int | None) -> str | None          # kept as today
def run_deadline_reminders(db, *, today: date | None = None) -> dict

# app/notices/alerts.py
def alert(db, *, org_id: str, user_id: str, notice: Notice | None, event_type: str, subject: str,
          due: date | None, key: dict[str, str]) -> bool
    # once per (user, event_type, key): in-app Notification (status "sent") + email Notification
    # (status "queued"); body = notice ref, title, due date, secure link ONLY; records alert_sent
def alert_admins(db, *, org_id: str, event_type: str, subject: str, body: str, key: dict[str, str]) -> int
def admin_user_ids(db, org_id: str) -> list[str]             # active users holding admin_panel:access
async def deliver_queued_emails(db, *, ids: list[str] | None = None, limit: int = 200, resend=None) -> dict
def run_ack_watch(db, *, now: datetime | None = None) -> dict

# app/notices/mail.py
def is_legal_notice(db, org_id: str, subject: str, body: str, attachment_names: list[str]) -> bool
    # gateway "notice_email_triage_agent"; any failure → False (the email stays on the intake path)
def file_email_as_notice(db, *, org_id: str, from_email: str | None, subject: str, body: str,
                         received_at: datetime | None, external_message_id: str,
                         attachments: list[tuple[str, str, bytes]]) -> dict   # {id, ref, deduped}

# app/integrations/ecourts.py — the ONLY eCourtsIndia HTTP caller
class CourtProvider(Protocol):
    name: str
    def get_case(self, cnr: str) -> ProviderCase: ...                  # CaseNotFound
    def refresh(self, cnr: str) -> None: ...
    def bulk_refresh(self, cnrs: list[str]) -> None: ...               # 2..50
    def bulk_refresh_status(self, cnrs: list[str]) -> dict[str, RefreshStatus]: ...  # free
    def search(self, query: SearchQuery) -> list[ProviderCaseSummary]: ...
    def order_text(self, cnr: str, order_ref: str) -> bytes | str | None: ...
class EcourtsIndiaProvider: ...      # live, sync httpx, Bearer settings.ecourts_api_key
class MockCourtProvider: ...         # deterministic fixtures in _ecourts_mock.py, never networks
def get_court_provider() -> CourtProvider | None
    # None when not settings.court_sync_enabled; MockCourtProvider when settings.mock_ecourts;
    # None when live and no key; else EcourtsIndiaProvider
# Exceptions (all subclass CourtProviderError(code: str, message: str, billed: bool)):
#   CaseNotFound "CASE_NOT_FOUND"(billed False) · OutOfCredits "OUT_OF_CREDITS" · RateLimited "RATE_LIMITED"
#   AuthFailed "AUTH_FAILED" · ProviderDown "PROVIDER_DOWN" (5xx, timeout, refresh FAILED) · FormatChanged "FORMAT_CHANGED"
# Models (pydantic): ProviderParty, ProviderHearing, ProviderOrder(ref, kind, order_date, description),
#   ProviderCase(cnr, is_official_cnr, court_level, court_name, court_code, case_number, case_type,
#   filing_year, filing_date, title, status, stage, next_hearing_date, last_hearing_date, decision_date,
#   disposal_type, judges, court_number, parties, advocates, hearings, orders, linked_cases, transfers,
#   service_details: list[str] | None, provider_updated_at), ProviderCaseSummary(cnr, court_level,
#   court_name, case_number, case_type, filing_year, filing_date, parties), RefreshStatus(pending|done|failed),
#   SearchQuery(litigants, name_match_mode, case_numbers, court_levels, cnrs, filed_from, filed_to,
#   page_size<=200, newest_first=True)

# app/notices/court/provider_calls.py
def court_mode() -> Literal["live", "mock", "off"]
class CourtCalls:                    # wraps get_court_provider(): gate, auth-block, rate limit, ledger
    def __init__(self, db, org_id: str, *, purpose: str, court_case_id=None, sync_run_id=None, notice_id=None)
    # same six methods as CourtProvider; each writes a court_provider_call row (billed/cost per
    # policy.PRICES[settings.ecourts_plan]); before a call counts ledger rows in the last 60 s /
    # 3600 s and sleeps to the next minute (minute cap) or raises RateLimited (hour cap).
    # Raises CourtSyncOff when mode is off, ProviderBlocked when the auth block is set.

# app/notices/court/policy.py — constants (plan §14 "Developer"-owned values)
FAILURES_BEFORE_NOT_VERIFIED = 3; STALE_DAYS = {"daily": 3, "weekly": 14}; FINAL_CHECK_DAYS = (7, 30)
REFRESH_WAIT_MINUTES = 30; DISCOVERY_LOOKBACK_DAYS = 30; REFRESH_NOW_PER_HOUR = 5
BULK_MAX = 50; TICK_BUDGET_SECONDS = 600
PRICES = {"payg": {"search": 0.60, "case": 1.50, "refresh": 0.15, "order": 3.75},
          "enterprise": {"search": 0.20, "case": 0.50, "refresh": 0.05, "order": 1.25}}  # INR ex-GST
OFFICIAL_PORTALS: dict[str, str]   # by court_level / tribunal type → portal URL

# app/notices/court/matching.py
def run_match(db, calls: CourtCalls, notice: Notice) -> str   # new court_match_state
def process_pending_matches(db, org_id: str, *, until: float) -> int
# app/notices/court/sync.py
def check_frequency(case: CourtCase, open_notices: list[Notice], today: date) -> str   # pure
def diff_records(old: dict | None, new: dict) -> list[tuple[str, object, object]]     # pure
def schedule_due_checks(db, *, today: date) -> dict
def run_tick(db) -> dict                        # single-flight; re-dispatches itself while refreshes pend
def apply_case_record(db, case: CourtCase, record: ProviderCase, run: CourtSyncRun, *, baseline: bool) -> list[CourtCaseChange]
def record_gate_state(db, org_id: str) -> None  # audits court_sync.gate_changed on change
# app/notices/court/orders.py
def fetch_new_order_texts(db, org_id: str, *, until: float) -> int
async def run_order_reading_job(db, job: JobRun) -> None
# app/notices/court/discovery.py
def is_similar_name(our_names: list[str], party: str) -> bool  # not normalized-equal to any of ours
def run_discovery(db, org_id: str, *, today: date) -> dict
# app/notices/court/spend.py
def month_spend(db, org_id: str, month: str) -> dict
def check_spend_thresholds(db, org_id: str, *, now: datetime) -> list[int]   # alerts once per (month, pct)
```

## Component design

### Backend

- **Models:** `app/notices/models.py` — `Notice`, `NoticeDocument`, `NoticeEvent`,
  `NoticeDeadline`, `NoticeCategory`, `NoticeRoutingRule`, `NoticeCourtFact` + the
  vocabulary tuples (`STATUSES`, `CLOSURE_REASONS`, …). `app/notices/court/models.py`
  — `CourtCase`, `CourtCaseOrder`, `CourtSyncRun`, `CourtCaseChange`,
  `CourtCaseCandidate`, `CourtProviderCall`. All 13 registered in `app/models.py`
  `__all__` (old `Notice`, `NoticeDocument`, `NoticeEvent` names keep pointing at the
  new classes).
- **Schemas:** `app/notices/schemas.py` (request models above + response models
  mirroring the TS interfaces); `app/notices/court/schemas.py` (court request/response
  models). AI output models in `app/ai/schemas.py`:
  - `NoticeReadingOutput` — fields of `NoticeReading` minus `status`,
    `failure_reason`, `prompt_version`, `read_at`; each suggestion is a nested model
    `{value, confidence: Literal["high","medium","low"]}`; `category_key` value must be
    one of the keys listed in the prompt (code re-validates against active categories);
    deadline `runs_from` limited to `notice_date|receipt|service|other`.
  - `OrderDeadlineOutput` — `{deadlines: list[DeadlineWording], confidence}` where
    `DeadlineWording` = `NoticeDeadlineFacts` with `runs_from` in `order_date|other`.
  - `NoticeEmailVerdict` — `{is_legal_notice: bool, confidence, reason: str (≤300)}`.
- **AI agents** (standalone-agent pattern, see Decisions §1): `agent_catalog.STANDALONE_AGENTS`
  gains `notice_reading_agent` (`app.notices.reading.run_reading_job`, temp 0.0),
  `notice_order_deadline_agent` (`app.notices.court.orders.run_order_reading_job`,
  temp 0.0), `notice_email_triage_agent` (`app.notices.mail.is_legal_notice`, temp
  0.0); `notice_extraction_agent` is removed; `notice_response_agent` stays.
  `gateway/features.py`: `_AGENT_CALL_SHAPE` entries `("read_legal_notice", 1500)`,
  `("read_order_deadlines", 800)`, `("classify_notice_email", 200)`; new
  `_AGENT_OUTPUT_MODELS = {"notice_reading_agent": NoticeReadingOutput,
  "notice_order_deadline_agent": OrderDeadlineOutput, "notice_email_triage_agent":
  NoticeEmailVerdict}` passed as `output_model` (the gateway then derives the tool
  schema and validates). Prompt version ids: `notice_reading_agent@1.0.0`,
  `notice_order_deadline_agent@1.0.0`, `notice_email_triage_agent@1.0.0`; prompts
  `_NOTICE_READING_AGENT`, `_NOTICE_ORDER_DEADLINE_AGENT`,
  `_NOTICE_EMAIL_TRIAGE_AGENT` in `prompt_versions.py` (section 9) + index entries;
  `_NOTICE_EXTRACTION_AGENT` removed. Every agent gets `UNTRUSTED_INPUT_GUARD` (agent
  layout). Prompt rules: copy wording, never compute a date, use only the listed
  category keys, `addressed_to` is the recipient as printed, confidence per field.
  Mock payloads in `_claude_mock.py`: `read_legal_notice` → every suggestion null with
  confidence `low` and `deadline.facts = {"stated": false, …}`;
  `read_order_deadlines` → `{"deadlines": [], "confidence": "low"}`;
  `classify_notice_email` → `{"is_legal_notice": false, "confidence": "low",
  "reason": "Mock mode"}` (so existing intake mail tests are unaffected).
- **Service functions** (org scoping + audit per function):
  - `access.py` — see interfaces; every query starts from `visible_filter` or
    `Notice.org_id == user.org_id`.
  - `registration.py` — upload path: route calls `ingest_upload` (size cap, empty,
    MIME allowlist, magic sniff, ClamAV) then `register_notice` in a threadpool;
    delete-bytes-on-failure invariant mirrors `create_contract_from_upload`. Audit
    `notice.registered` (+ `duplicate_flagged`).
  - `reading.py` — `run_reading_job`: per pending document read bytes
    (`storage_service.read_bytes`), `_resolve_extracted_text` (Documents reader →
    `extract_text` → OCR), store text/method/quality/ocr_used; no text →
    reading failed `"No readable text was found in the file (it may be a poor scan)."`;
    else gateway `structured_sync("notice_reading_agent")` with the first 12,000 + last
    4,000 chars, active category keys and our entity names; on any exception →
    `failure_from_exception(exc)` reason stored as `review_reason`, `reading.status =
    "failed"`, job FAILED with the failure payload, notice `needs_review`
    (FR-016; no heuristic fallback). On success: clean values (`_clean_date`,
    `clean_deadline` incl. `date_in_quote`), store `reading`, apply suggestions to
    columns (category by active key, entity via `match_entity`), apply notice deadline
    (`apply_notice_deadline`), then court reference present (`printed_cnr` or
    `case_number`) and `court_mode() != "off"` and not (`court_level == "SC"` and not
    `settings.ecourts_supreme_court_matching`) → `court_match_state="queued"`,
    `review_state="matching"`, commit, dispatch `court_sync_tick`; otherwise
    `court_match_state` = `unavailable` (with reason) when a reference exists, then
    `settle_review`. Audit `notice.read` / `notice.reading_failed`.
  - `checks.py` — (a) entity: `legal_entity_id` set **and** the AI's `addressed_to`
    (or the reviewer's choice) matched exactly one entity; (b) category set and active;
    (c) an active `notice`/`hearing` deadline exists or the linked case has a
    `next_hearing_date`; (d) no court reference, or `court_case_id` set, or
    `court_match_state == "left_unlinked"`. Reviewer `confirm` with category + entity
    sets `review_state="reviewed"` regardless of (c)/(d) and turns a pending
    `needs_confirmation` into `left_unlinked` (recorded). Routing only when
    `owner_user_id` is null. Audit `notice.checks_evaluated`, `notice.reviewed`.
  - `routing.py` — `select_rule`: active rules whose every set condition equals the
    notice's value (`cond_priority` compares to `notice.priority` if set, else the AI
    urgency); highest specificity, then `sort_order`, then `created_at`. Team = rule
    team, else default intake team (`TeamService.default_intake_team`). Owner =
    `pick_from_pool(team_id, strategy="round_robin", extra_load=open notices per
    member, active_users_only=True, exclude_user_id=filer if direction == "sent")` →
    `team_lead_user_id(team)` → same two steps on the default intake team → none
    (`routed_via="none"`, admins alerted once). Priority = rule priority unless
    `priority_set_by == "person"`; ack limit = rule's, else 1,440 min (default team).
    Audit `notice.routed` + `notice.assigned`.
  - `deadlines.py` — `count_deadline` replaces `compute_due` (same rules, anchors
    extended with `service` and `order_date`); labels:
    `'Counted from the notice: "<quote>" — <formula>'`,
    `'Counted from the order of <date>: "<quote>" — <formula>'`,
    `'Court record (via eCourtsIndia), provider updated <t>, checked <t>'`,
    `'Entered by <name> on <date>'`. Unconfirmed calculated deadlines remind with
    "(calculated, not yet confirmed)". Recount / hearing change supersede the old row.
    Reminder sweep: active deadlines on notices whose status is not responded/closed,
    with an owner; stage rank stamp per deadline (`last_reminder_stage`) so each stage
    is sent once; in-app + email via `alerts.alert` (key `{deadline_id, stage}`).
  - `alerts.py` — email body template (plain + link) contains only ref, title
    (`subject` or `"Notice <ref>"`), due date (or "no due date"), link
    `{settings.app_base_url}/notices/{id}`; email `Notification.status` becomes
    `sent`/`failed`/`mocked` with `provider_message_id`/`error_message` on delivery.
    `run_ack_watch`: for notices with owner, `acknowledged_at IS NULL`, status not in
    (responded, closed): `now ≥ ack_due_at` and not reminded → remind owner; `now ≥
    ack_due_at + ack_limit` and not escalated → alert team lead (else default-team
    lead, else admins). Stamps make both once-only.
  - `service.py` — `NoticesService`: `list_notices`, `summary`, `get_detail`,
    `serialize_row`, `serialize_detail` (incl. `allowed_actions`), `patch`,
    `acknowledge` (channel `"api"` when `request.state.auth_method == "api_key"`, else
    `"web"`; status open→acknowledged; draft keeps draft), `reassign`
    (`assign_owner`; acknowledged → open; ack reset), `draft_reply` (existing
    `drafting.draft_notice_response`, adapted facts), `record_response` (status
    responded; FR-034 stops reminders by query), `escalate` (existing intake
    `create_request` pattern; status escalated), `not_ours`, `move_to_intake` (intake
    request from the notice: subject, summary, extracted text excerpt ≤ 8,000 chars,
    original files attached via `IngestService._ingest_attachment`; closes with
    `moved_to_intake`), `close` (409 when closed; `closed_at` stamped once),
    `mark_sent`, `clear_duplicate`, `set_legal_hold`, `delete` (soft delete; on hold →
    audit `notice.delete_refused`, **commit the audit row**, then 409), document
    content (audit view/download), review (`checks.settle_review`), read_again.
    Search: `q` matches `ref`, `subject`, `counterparty_name`, `case_number`,
    `printed_cnr`, linked `provider_case_id` (ILIKE with `like_contains`) OR
    `EXISTS notice_document` FTS (`websearch_to_tsquery('english', q)` against the
    indexed expression, only when `fts_usable`).
  - `admin.py` — categories CRUD/reorder/`ensure_default_categories`; rules
    CRUD/reorder (org checks on team/category/entity → 404).
  - `reports.py` — every figure filtered by `visible_filter`; spend only for admins.
  - `mail.py` — M365: in `IngestService.poll_mailbox`, before `ingest_message`, when
    the message is not already filed as a notice or request: fetch attachments, call
    `is_legal_notice`; true → `file_email_as_notice` (email body stored as
    `email.txt`, role `email_body`, header lines From/Date/Subject; attachments each
    through `check_incoming_file`, rejected ones listed in a `registered` event body,
    never stored) and `continue` (no intake request, no auto-ack). Gmail: in
    `sync_gmail_inbox` after `is_clm_related` passes and before `ingest_message`, same
    call. Idempotent on `uq_notice_org_source_message`.
  - `court/service.py` — panel serialization (labels per FR-060: a field shows
    `entered_by` when an active manual fact exists that is newer than the case's
    `last_success_at`; else `court_record` when the case has a successful check
    (`available=false` when the field is missing → UI "not available from source");
    else `not_verified`), refresh request (advisory lock on the user id, count manual
    runs in rolling 60 min, 429 with `Retry-After`; gate off → 200 `gate_closed`, no
    run; active run exists → 200 `already_running`; else insert queued run, commit,
    `court_sync_tick.delay()`), search (`CourtCalls(purpose="link")`; a typed CNR is
    looked up, a TRIBUNAL record → 422; results stored as `match` candidates), link
    (candidate → upsert `court_case`, set method `confirmed_by_person`, queue a
    `link` run, re-settle checks), unlink (clears link; case checks stop when no open
    notice remains), leave-unlinked, manual facts (`NoticeCourtFact` +
    `court_case_change` with `source="person"` when a case is linked + hearing
    deadline when `next_hearing_date`), possible cases list/accept/dismiss, admin
    overview/settings/provider check.
  - `court/matching.py` — order: SC with flag off → `unavailable`; `printed_cnr` →
    `get_case`; `CaseNotFound` → `refresh` + `waiting_refresh` (re-read when
    `bulk_refresh_status` says done; still missing → `needs_confirmation`, reason
    "The court data provider does not hold this case."); found → link
    `cnr_verified` iff a party name normalized-equals one of the entity's
    names/aliases, else `needs_confirmation` with the case as candidate.
    `case_number` (+ court) → `search(case_numbers=[n], court_levels=[level])`,
    keep results whose normalized court name equals the notice's (none equal →
    "court not recognised" → `needs_confirmation`, FR-054), exactly one with our
    entity as party → `case_number_match`. Party names → one `search` per name in
    `[entity.name, *aliases]` with `litigants=[name, counterparty]`, `court_levels`
    when known, filter `filing_year ∈ case_year ± 1`, union by CNR; exactly one →
    `single_name_match`; else `needs_confirmation` with candidates. Provider errors
    keep the state `queued` for the next tick; after `REFRESH_WAIT_MINUTES` from
    `court_match_queued_at` (or a blocked provider) → `needs_confirmation` with a plain
    reason. When the state settles, `settle_review` runs. Linking creates the case's
    first copy as **baseline** (no change alerts, existing orders `baseline=true`).
  - `court/sync.py` — `schedule_due_checks` (01:00 UTC): for every case with an open
    notice and frequency ≠ stopped — daily when hearing ≤ 7 days, no next hearing, an
    active order deadline ≤ 7 days on any of its notices, or last check failed; weekly
    when ≥ 7 days since `last_checked_at`; disposed → `final_check` runs at
    `disposed_on + 7` and `+ 30`, then `stopped`; no open notice → `stopped`
    (`no_open_notices`). Insert queued runs (`ON CONFLICT DO NOTHING` on the active-run
    index). Stale flag: `last_success_at` older than `STALE_DAYS[freq]` → `stale` + owner
    alert once per (case, last_success_at). `run_tick` (*/2, and re-dispatched with a
    15 s countdown while refreshes pend): `pg_try_advisory_lock(<own key space>, 0)` or
    return; `record_gate_state`; skip all provider work when off/blocked; process
    matches; queued runs → `bulk_refresh` in groups ≤ 50 (single → `refresh`) →
    `refreshing`; `bulk_refresh_status` → done → `reading` → `get_case` →
    `apply_case_record` (one transaction per case: diff, `court_case_change` rows,
    case columns + `record`, manual facts replaced, hearing deadlines upserted, new
    orders inserted, alerts, audit, notice events); FAILED → `PROVIDER_DOWN`; pending
    past 30 min → `REFRESH_TIMEOUT`. Failure handling: never touch `record`/values;
    `consecutive_failures += 1`, `sync_state = failing`, at 3 → `not_verified` + owner
    alert; `CaseNotFound` → one `refresh` + retry (`refetch_requested`), still missing →
    `not_verified` + owner alert; `OutOfCredits` → admin alert at once (key = date),
    affected cases `stale`; `AuthFailed` → set `court_provider_state.blocked = "auth"`
    with key fingerprint, admin alert, stop; `RateLimited` → sleep to next minute,
    continue (3 in one tick → stop); `FormatChanged` → rollback that case, run failed,
    admin alert (key = date + code). Then `fetch_new_order_texts`, then
    `check_spend_thresholds`. Alerts (FR-071): `next_hearing_date` set/changed →
    `hearing`; new non-baseline order → `order`; `status` changed or `disposal_type`
    set or a transfer appears → `status`; `stage` changed → `stage`; nothing else.
    Each alerting change row gets `alerted_at` in the same transaction (FR-072).
  - `court/orders.py` — for new non-baseline orders with `text_state=pending`:
    `order_text` (PDF bytes → `extract_text`, text → stored); none → `unavailable` +
    owner alert "A new order exists; its text could not be fetched, so no deadline
    was counted. Add one by hand if needed." (FR-088); text → job
    `notice_order_reading` → `OrderDeadlineOutput` → `create_order_deadline` on every
    open notice of the case (anchor `order_date`; uncountable wording → owner told to
    set it by hand).
  - `court/discovery.py` — gate + single-flight (same lock; busy → Celery retry
    countdown 120 s, max 10). Per active entity, per name in `[name, *aliases]`:
    `search(litigants=[name], name_match_mode="phrase", filed_from=today-30,
    newest_first=True)`; skip CNRs that are a `court_case` with any notice, or any
    existing discovery candidate (any status); insert candidate with
    `matched_name`, `matched_party`, `similar_name`. Accept → `register_notice`
    (direction received, source discovery, no files, `review_state` set by checks),
    upsert + link case (`confirmed_by_person`), queue `link` run, `settle_review`
    (fails category → Needs review, FR-091). Dismiss → status dismissed, recorded.
  - `court/spend.py` — month spend by purpose from the ledger; thresholds from
    `notices.court_settings`; `alert_admins` key `{month, pct}`; never changes any
    schedule (FR-083).
- **Router:** `routes.py` (rows 1–37) and `court/routes.py` (rows 38–52); thin;
  `upload_notice` and `add_document` use `await ingest_upload(...)` +
  `run_in_threadpool(service.…)` (keeps `test_async_paths_offload_blocking_work`
  meaningful). Module-level guards keep the names `_NOTICES_VIEW`, `_NOTICES_ADD`,
  `_NOTICES_EDIT`, `_NOTICES_DELETE`.
- **Celery** (`app/jobs/tasks.py`, thin tasks; `celery_app.beat_schedule`):

  | Task | Beat | Body |
  |---|---|---|
  | `notice_ack_watch` | `"notice-ack-watch"` `crontab(minute="*/15")` | `alerts.run_ack_watch` + `deliver_queued_emails` |
  | `send_notice_reminders` (rewritten) | existing `"send-notice-reminders"` 08:05 UTC | `deadlines.run_deadline_reminders` + `deliver_queued_emails` |
  | `deliver_notice_emails(ids: list[str] | None = None)` | none (dispatched after commit) | `alerts.deliver_queued_emails` |
  | `court_sync_schedule` | `"court-sync-schedule"` `crontab(hour=1, minute=0)` (06:30 IST) | `sync.schedule_due_checks` per org, then `court_sync_tick.delay()` |
  | `court_sync_tick` | `"court-sync-tick"` `crontab(minute="*/2")` | `sync.run_tick` |
  | `court_discovery` (bind, retry) | `"court-discovery"` `crontab(hour=1, minute=30)` (07:00 IST) | `discovery.run_discovery` per org |

  `_run_ai_job` gains branches `notice_reading` → `reading.run_reading_job` and
  `notice_order_reading` → `court.orders.run_order_reading_job`. Idempotency keys:
  `notice_reading:{notice_id}:{n}` (n = count of earlier reading jobs + 1),
  `notice_order_reading:{order_id}`.
- **Settings** (`app/core/config.py`):

  | Field | Default | Note |
  |---|---|---|
  | `mock_ecourts: bool` | `False` | code default off (CLAUDE.md); conftest forces true; dev compose forces true |
  | `court_sync_enabled: bool` | `False` | the go-live gate; applies in every environment, mock included |
  | `ecourts_api_key: str | None` | `None` | secret; server only |
  | `ecourts_base_url: str` | `"https://webapi.ecourtsindia.com/api/partner/"` | |
  | `ecourts_plan: Literal["payg","enterprise"]` | `"payg"` | selects `policy.PRICES` |
  | `ecourts_timeout_seconds: float` | `30.0` | |
  | `ecourts_rate_per_minute: int` | `90` | below the 100/min limit |
  | `ecourts_rate_per_hour: int` | `2800` | below the 3,000/h limit |
  | `ecourts_supreme_court_matching: bool` | `False` | FR-050; flip after the provider confirms SC lookup |

  `validate_runtime_settings` (prod/staging): add `("MOCK_ECOURTS",
  settings.mock_ecourts)` to `enabled_mocks`; problem `"set ECOURTS_API_KEY (required
  when COURT_SYNC_ENABLED is on)"` when the gate is on without a key; problem
  `"ECOURTS_BASE_URL must be https"`. `test_phase10_security_hardening.py`: locked-down
  fixture adds `mock_ecourts=False` (gate stays default off → valid); new
  parametrised cases for the two court problems. conftest: add `"MOCK_ECOURTS"` to the
  forced mocks and `os.environ["COURT_SYNC_ENABLED"] = "true"`. Dev compose
  `x-dev-app-env`: `MOCK_ECOURTS: "true"`, `COURT_SYNC_ENABLED: "true"`.
  `deploy/backend.env.example` + `backend/.env.example`: `MOCK_ECOURTS=false`,
  `COURT_SYNC_ENABLED=false`, `ECOURTS_API_KEY=`, `ECOURTS_PLAN=payg`.
- **RBAC:** `rbac.py` — `NOTICE_PERMISSIONS` gains `notice:assigned`; defaults:
  member + approver + legal_reviewer get it (admin has all). No new role.
  `menu_security/catalog.py` — `notices` and `notice_detail` read perms become
  `{"notice:read", "notice:assigned"}`. Existing orgs get both via migration 0085;
  new orgs via `bootstrap_roles`/`ensure_org_access`.
- **Assistant tools** (`tool_runtime.py`, `tool_registry.py`): `list_notices`,
  `read_notice`, `draft_notice_response` call the new service with the same
  visibility (registry permission becomes `notice:assigned`); `create_notice` is
  unregistered (Open question Q1). `teams.py` `_uses` lists notice routing rules so
  a team used by a rule cannot be deleted (409, existing pattern).

### Frontend (Next.js page/component tree)

- `src/app/(app)/notices/page.tsx` — Notices list (screen 1). `Tabs` Open · Needs
  review · Confirm match · Possible new cases · Closed (queue tabs only when
  `summary.viewer.can_see_all`), `StatCard` row (open, overdue, due this week,
  unacknowledged), Upload / Record outgoing buttons when `viewer.can_create`.
  - `_filters.tsx` — every FR-044 filter (`Select`, `Input type="date"`, search box) →
    `NoticeListParams` (URL query state).
  - `_notice-table.tsx` — `Table` rows per FR-045: ref, subject, entity, category,
    owner · team, status `Badge`, next deadline + source label + "calculated, not yet
    confirmed", court status + sync state `Badge`, acknowledged / waiting time;
    duplicate flag. Row link → `/notices/{id}` (Open/Closed), `/notices/{id}/review`
    (Needs review), `/notices/{id}/match` (Confirm match). `EmptyState` per tab.
  - `_possible-cases.tsx` — Possible new cases (screen 5): candidate table with the
    matched name highlighted (`<mark>` styled with `bg-warning-subtle`), "Similar name"
    `Badge`, Accept / Dismiss (`useConfirm`), pagination, `EmptyState`.
  - `_upload-modal.tsx` — `Modal`: file, received via, received on, served on.
  - `_outgoing-modal.tsx` — `Modal`: subject, counterparty, entity, category (active
    only), notice date, summary, priority, optional reply deadline.
- `src/app/(app)/notices/[id]/page.tsx` — Notice detail (screen 2), FR-099 layout.
  - `_document-viewer.tsx` — PDF in `<iframe>`, image `<img>`, text `<pre>` from an
    object URL (`noticesApi.documentBlob`); Download button. Each view hits the audited
    content endpoint.
  - `_reading-panel.tsx` — AI suggestions with confidence `Badge`s, check list
    (pass/fail + detail), "Correct / confirm" opens `_review-form.tsx` when
    `allowed_actions` has `review`.
  - `_review-form.tsx` — shared correct/confirm form; debounced
    `noticesApi.previewDeadline` shows the counted due date (FR-015).
  - `_deadlines-panel.tsx` — active deadlines with kind, source label, unconfirmed
    label, Confirm / Replace / Cancel / Add; collapsed history (superseded/cancelled).
  - `_court-panel.tsx` — values with exactly one label each (`label_text`),
    "not available from source" when `available=false`, provider-updated + checked
    times, hearings, orders, recent changes, manual facts, official portal link,
    Refresh now (disabled with `next_allowed_at` text; polls `courtApi.run` every 3 s
    until done, then shows updated/unchanged/failed + reason), Link/Unlink, "Enter
    facts" `Modal`, "Full history" `Modal` (`courtApi.history`). Gate off → MessageBar
    "Court data is switched off. Values show as Not verified."
  - `_ownership-panel.tsx` — owner, team, routed via/rule, ack due / acknowledged
    by/at/channel.
  - `_timeline.tsx` — `NoticeEvent` list, newest first.
  - `_action-bar.tsx` — buttons enabled only when listed in `allowed_actions`.
  - `_action-modals.tsx` — Reassign (`noticesApi.assignees`), Record response,
    Escalate, Not ours (reason required), Move to Legal Intake, Close, Mark sent,
    Draft reply (editable `Textarea`, saved via `update({draft_reply})`; copy-only,
    nothing sent).
- `src/app/(app)/notices/[id]/review/page.tsx` — Needs review (screen 3): failed
  checks, `_review-form.tsx` with preview, document viewer beside it.
- `src/app/(app)/notices/[id]/match/page.tsx` — Confirm match (screen 4): candidates
  table (Link), search form (CNR / case number + level + year / party name), Leave
  unlinked; tribunal hint "pick tribunal cases from search results".
- `src/app/(app)/notices/reports/page.tsx` — the eight FR-046 reports (cards/tables).
- `src/app/(app)/admin/page.tsx` — NAV group "Notices" with `notice-routing`
  ("Notice routing") and `court-data` ("Court data").
  - `_notice-routing.tsx` — Admin routing (screen 6): rules table (order up/down →
    reorder), categories list (add, rename, reorder, deactivate), edit-rule `Modal`
    (conditions, team, ack limit, priority, active).
  - `_court-data.tsx` — Admin court data (screen 7): sync-off warning
    (`MessageBar` tone warning, prominent, FR-097), spend vs budget by purpose,
    health counts, provider status + "Check provider", aliases (read-only list linking
    to Entities), budget/threshold form, schedule text.
  - `_parties-register.tsx` — aliases chip editor on legal entities.
  - `_roles-teams-forms.tsx` — "Lead" toggle per member (one per team).
- `shared.ts` — tones/labels for statuses, closure reasons, check keys, sync states,
  match methods ("CNR verified", "Case number match", "Single name match",
  "Confirmed by <name>"); the TS `computeDue` mirror is deleted (server preview is the
  only counter).
- New shared primitives in `src/components/ui.tsx`: **none**. Confirmed exported:
  `Button, Card, CardHeader, CardTitle, CardBody, Badge, Input, Textarea, Select, Field,
  Table, THead, TH, TR, TD, Spinner, CenterSpinner, EmptyState, ErrorState, LoadError,
  MessageBar, NotFound, SkeletonRows, Breadcrumbs, PageHeader, Modal, useConfirm,
  StatCard, Tabs`. Icons `lucide-react`; toasts `useToast`. No `bg-white`.
- Demo-mode behavior: none — the repo has no `src/lib/demo.ts` (constitution
  mention is stale); pages show `LoadError` without a backend like the current
  notices page.

## Test strategy

- **Backend pytest** (all with `MOCK_CLAUDE` + `MOCK_ECOURTS` forced; happy + failure +
  403/404 per endpoint):
  - `test_notice_registration.py` — AC-001/003/004/005/006/007/008: upload registers
    with ref + received fields; type mismatch 415, oversize 413, infected (patched
    `_scan_for_malware`) 422 → no `storage_object`/bytes left; forced failure after
    `save_bytes` deletes the key; download bytes hash = upload hash; scanned PDF →
    OCR text (mock Reducto) + quality; duplicate hash flagged, both kept; empty table
    after migration.
  - `test_notice_mailbox.py` — AC-002: M365 and Gmail paths with patched
    `is_legal_notice` true → notice with email body + attachments, no
    `intake_request`; false → intake request as before; redelivery dedupes; a rejected
    attachment stores nothing.
  - `test_notice_reading_checks.py` — AC-009..015: injected instruction text with a
    model payload carrying an explicit date absent from the quote → dropped, no AI date
    reaches a deadline; all-pass → routed without review; unmatched / two-entity
    names; no category; no wording and no court date; court reference unlinked; review
    correction recorded (reviewer, before/after, document sha unchanged); preview
    endpoint; AI failure (gateway raises) → needs_review with plain reason, no
    suggestions.
  - `test_notice_routing_ack.py` — AC-017..022, AC-034: specificity, order tie-break,
    default team; three members (one inactive member row, one at capacity) → rotation;
    no eligible → lead; alert body contains only ref/title/due/link; delivered alert ≠
    ack; acknowledge records user/time/channel; 2 h rule → reminder at 2 h, lead at
    4 h (frozen clock), still open; unacknowledged filter; reassign alerts new owner +
    timeline from/to.
  - `test_notice_deadlines.py` — AC-023..027: kinds + labels; "within 15 days of
    receipt" counted, unconfirmed then confirmed (who/when); DB check rejects a
    confirmed calculated row without confirmer; stages once (repeat run sends
    nothing); received date corrected → superseded + needs confirmation; stop on
    responded/closed/not ours.
  - `test_notice_actions.py` — AC-028..035, AC-039: draft reply stored, nothing sent;
    response → responded; escalate → linked request; not ours without reason 422,
    with reason closed + file still downloadable; move to intake; second close 409,
    `closed_at` unchanged; outgoing draft routed to next member (not filer), alerted,
    ack required, reply deadline reminded, mark sent → open; legal hold delete 409 +
    audit row committed.
  - `test_notice_visibility.py` — AC-052, AC-080..083: HR-team member sees only own/team
    notices; queue tabs/possible cases 403; invisible notice court/doc/deadlines → 404;
    admin routes 403 for non-admin; other-org notice 404; every mutation writes an
    audit row + event (parametrised over the mutation endpoints).
  - `test_notice_search_reports.py` — AC-036..038: case number, FTS phrase, status
    filter; tab membership + counts; reports exclude an invisible notice.
  - `test_notice_admin.py` — AC-016: deactivated category not offered (outgoing 422)
    but kept on existing notices; rules CRUD/reorder; aliases on legal entities; team
    lead single.
  - `test_ecourts_provider.py` — live client against `httpx.MockTransport`: 200 parse,
    404 → CaseNotFound (not billed), 402, 429, 401/403, 5xx, malformed body →
    FormatChanged; mock provider deterministic; `get_court_provider()` returns None
    when the gate is off.
  - `test_court_matching.py` — AC-041..048, AC-053: cnr verified; refresh-onboard then
    found; entity not a party → confirm; case number one vs two; names one / zero /
    several; unknown court → confirm (no error); SC flag off → unavailable;
    typed tribunal CNR → 422; alias used; two notices share one case.
  - `test_court_panel_refresh.py` — AC-049..051, AC-084, AC-077: one label per value,
    "not available" flags, no service section, portal URL; 6th press → 429 +
    `Retry-After`, no ledger row; gate off → `gate_closed`, no provider call (provider
    spy), values Not verified.
  - `test_court_sync.py` — AC-054..060: frequency tiers; final checks then stopped;
    all notices closed → stopped; 120 due cases → ≤ 50 per bulk call, ledger-based rate
    respected (fake clock), active-run unique index blocks a second run; hearing change
    → alert + hearing deadline superseded + change row with both times; judge-only
    change → no alert; second run no duplicate alert; history complete.
  - `test_court_failures.py` — AC-061..065: not found → refetch → not_verified +
    alert, record unchanged; down 3 runs → not_verified, recovery on 2nd → no alert;
    402 → admin alert + stale; 401 → blocked, next tick makes no call, provider-check
    clears; malformed → nothing saved, admin alert; manual fact "Entered by" then
    replaced by court value (history kept); stale after 3 days.
  - `test_court_spend_gate.py` — AC-066/067/068/076/078/079: 80 % and 100 % alerts once
    each per month, checks still scheduled; admin overview fields; no real HTTP in the
    suite (transport guard asserting `EcourtsIndiaProvider` is never constructed when
    `mock_ecourts`); discovery skipped when gate off; settings PATCH with an unknown
    field 422 and non-admin 403; gate change audited by `record_gate_state`.
  - `test_court_orders.py` — AC-069..071: "reply within 4 weeks" → order deadline
    counted from order date, reminders active, unconfirmed; injected instruction
    ignored (payload validated, no computed date); text unavailable → owner told, no
    deadline.
  - `test_court_discovery.py` — AC-072..075, AC-085: linked + dismissed skipped,
    highlight fields; "ABC Logistics Ltd" for "ABC Ltd" flagged similar; accept →
    notice linked, no category, Needs review, routed only after category set; no
    accept → no notice; dismissed never returns.
  - Edited: `test_phase10_security_hardening.py` (locked-down fixture + court problems),
    `test_notice_reminder_stages.py` (stage helper on deadlines),
    `test_notice_response_draft.py` (new facts), `test_ai_gateway_phase3.py` (new
    agents, output models), `test_upload_ingest_shared.py` /
    `test_async_paths_offload_blocking_work.py` (new handler names
    `upload_notice`, `add_document`; tool handlers `_list_notices`,
    `_draft_notice_response`), `test_assistant_tools_contract_access.py`,
    `test_query_contracts_tool.py`, `conftest.py`.
- **Frontend vitest:** `shared.test.ts` (labels/tones, match-method text, unconfirmed
  label); `_notice-table.test.tsx` (row renders deadline source + sync state; empty
  state per tab); `_court-panel.test.tsx` (exactly one label per value, "not available
  from source", no service section when null, refresh disabled text); `_action-bar.test.tsx`
  (buttons follow `allowed_actions`); `_notice-routing.test.tsx` (rule form posts the
  frozen payload). Gates: `npm run typecheck`, `npm run test`.
- **Acceptance verification (/verify):** each AC above maps to the named test(s); the
  qa-engineer records pytest node ids per AC in `verification.md`, plus browser checks
  (local stack, `MOCK_ECOURTS`) for AC-037, AC-040, AC-049, AC-050, AC-067, AC-080 UI
  tab hiding, and FR-103 empty states; SC-003 (20–30 real notices) and SC-004/005 are
  Phase B–D field trials on a sandbox key, recorded as manual evidence, not CI.

## Phasing (for /tasks waves)

| Phase | Spec story | Backend scope | Frontend scope | Done when |
|---|---|---|---|---|
| 0 (wave 1) | — | db: models + 0084 (+ 0085 after it); be: schemas (both files), settings/validate/conftest/phase10, rbac + catalog, AI output models + catalog/features/prompts/mock payloads, `integrations/ecourts.py` skeleton + mock | types.ts, endpoints.ts, api.ts, shared.ts | `alembic upgrade head`, `ruff`, typecheck pass |
| A (P1) | FR-001…047, 099, 100, 102, 103 | access, history, registration, reading, checks, routing (+ teams.py), deadlines, alerts, service, admin, reports, mail hooks, drafting, routes (rows 1–37), tasks/beat for reading + ack + reminders + email, assistant tools | list page (Open/Needs review/Closed), detail (no court panel), review page, reports page, admin routing tab, teams lead toggle | a notice runs its whole life with no court link |
| B (P2) | FR-048…065, 101, 095–098 (gate) | provider live client + mock complete, provider_calls, matching, court/service + routes 38–46, tick (matching + link/manual runs), parties aliases | court panel, match page, aliases editor | AC-041…053 pass on mock |
| C (P3) | FR-066…085 | sync schedule/apply/diff/alerts/failures, manual facts replacement, spend, routes 50–52, beat schedule + tick | admin court data tab, history modal | AC-054…068 pass |
| D (P4) | FR-086…094 | orders (text + reading job), discovery, routes 47–49, beat discovery | possible-cases tab | AC-069…076, AC-085 pass |

Within each phase, `app/jobs/tasks.py` + `celery_app.py` edits belong to one task.

## Risks & decisions

1. **AI registration follows the standalone-agent pattern, not `registry.py`
   SkillSpecs.** `SkillSpec`/`AIController.run_job_skill` are contract-scoped (they
   load a `ContractTextSnapshot` and a `Contract`); a notice is neither. The existing
   notice agents are standalone agents (`agent_catalog` + `gateway/features.py` +
   `prompt_versions.py`), so the new ones are too, with Pydantic output models wired
   through a new `_AGENT_OUTPUT_MODELS` map so the gateway validates them. Rejected:
   forcing notices through `AIController` (would need a fake contract/snapshot).
   *Discrepancy flagged:* the task brief says "registered in app/ai/registry.py".
2. **Timeline = `notice_event`, not `write_timeline_event`.** `resource_timeline_event`
   is pruned after 365 days (`prune_resource_timeline_event`), which would violate
   FR-047/FR-074 retention. Every mutation writes `write_audit_log` + `notice_event`
   through one helper (`history.record`). *Constitution discrepancy flagged.*
3. **No AI heuristic fallback for reading.** FR-016 forbids a guessed reading, so the
   old regex fallback is removed; a failed call lands the notice in Needs review with
   the outcome's plain reason and a "Read again" action. The email notice classifier
   fails closed to "not a notice" (the email then follows the unchanged intake path —
   nothing is lost).
4. **All provider calls in one single-flight loop.** A Postgres advisory lock makes
   concurrency 1 (≤ 10 by construction), and the rate caps count the ledger, so
   matching, scheduled checks, Refresh now, order text and discovery share one budget.
   Refresh waits are non-blocking (state machine + 15 s self re-dispatch + 2-minute
   beat). Rejected: per-request provider calls (concurrency 12 workers > 10, no shared
   rate count) and a Redis semaphore (more moving parts for the same result).
5. **The gate applies to the mock too.** `COURT_SYNC_ENABLED=false` means no court
   work at all, so AC-076/077 are testable with the mock on; dev compose and conftest
   switch both on. Production refuses `MOCK_ECOURTS` (standard mock rule). FR-096's
   "deliberate deployment-level action" is the env var; the change is audited when
   the tick (or admin overview) observes a value different from the stored
   `notices.court_sync_gate`. There is no API that switches it (non-admins get 403 on
   settings, anyone sending a switch field gets 422).
6. **One schema migration for all phases** (0084) plus one data migration (0085) up
   front, so later phases never need a migration task (and never two in parallel).
7. **`notice_ref_seq` kept** across the fresh start: new refs continue after the old
   ones, so an ID is never reused even across the replacement (FR-002).
8. **Original bytes reuse `storage_object`** (generic stored-bytes row, sha256 indexed)
   rather than a second blob table; the notice document copies `sha256` for the
   duplicate lookup. Bytes are never deleted except when registration itself fails.
9. **Server-computed `allowed_actions` and `viewer`.** The frontend `can()` helper
   returns true for any signed-in user, so UI gating must come from the server.
10. **Rotation is forced round-robin for notices** (`strategy="round_robin"`), counts
    open notices as load (`extra_load`) and skips non-active users; intake routing is
    unchanged (all new `pick_from_pool` arguments default to today's behaviour).
11. **Routing-rule priority.** A rule both matches on priority (`match_priority`
    against the person-set priority, else the AI urgency) and assigns one
    (`priority`), which wins unless a person set the notice's priority. Spec FR-019 is
    read this way; recorded so it is not re-derived.
12. **Fourth match method `case_number_match`.** FR-055 lists three labels but FR-052
    auto-links by case number; labelling that "single name match" would be false.
13. **Orders and records present at first link are a baseline**: no alerts, no paid
    order-text fetch for historic orders. Otherwise linking an old case would spend
    ₹3.75 per historic order and alert on everything.
14. **Reviewer confirm resolves a pending match as "left unlinked"**, so a routed
    notice is never also in Confirm match; a person can still link later (FR-048).
    A notice failing other checks too appears in both queues (two different decisions).
15. **Court facts by hand live on the notice** (`notice_court_fact`), because with the
    gate closed there is no case to hang them on (FR-095 needs manual entry without a
    link); a successful check of the linked case replaces them and keeps them as history.
16. **No contract link on notices.** The old `contract_id` (and its wall inheritance)
    is dropped: no FR creates one; scoping sentence only says contract access is
    unaffected.
17. **Live-key unknowns** (implemented behind `_parse_case`/`_parse_summary` and
    marked `# live-key:` in `ecourts.py`, verified in Phase B on the sandbox): case JSON
    field names, order list identifiers and download format (assumed PDF bytes →
    `extract_text`), `bulk-refresh-status` response shape, how `litigants[]` +
    `nameMatchMode` combine for two names, the filing-date filter parameter name, any
    credits/balance endpoint (none documented — "credits" shows the last 402 seen),
    Supreme Court lookup, refresh latency (design tolerates 5 s to 30 min).
18. **Mailbox notice classification adds one small model call per new email** on the
    M365 path (Gmail only after `is_clm_related` passes). Accepted: 200-token call.

- **FR traceability:**

| FR | Component(s) |
|---|---|
| 001 | routes `POST /notices/upload`, `registration.register_notice` |
| 002 | `notice.ref` from kept `notice_ref_seq`, `uq_notice_org_ref` |
| 003 | `mail.is_legal_notice` + `file_email_as_notice`, hooks in `ingest.poll_mailbox`, `gmail_sync` |
| 004 | `ingest_upload` / `check_incoming_file` (allowlist, sniff, size, ClamAV) |
| 005 | `register_notice` delete-on-failure, `storage_object` sha256/size/type |
| 006 | `reading.run_reading_job` text extraction + OCR, `notice_document.extraction_quality` |
| 007 | `possible_duplicate_of_id`, `duplicate/clear` |
| 008 | `GET …/documents/{id}/content` (audited), no write path to bytes |
| 009 | migration 0084 drops old tables |
| 010 | `notice_reading_agent`, `NoticeReadingOutput` per-field confidence |
| 011 | `UNTRUSTED_INPUT_GUARD`, `clean_deadline`/`date_in_quote`, `count_deadline`; confidence unused by checks |
| 012 | `checks.evaluate_checks` (a–d), `match_entity` |
| 013 | `checks.settle_review` → `routing.route_notice` or Needs review |
| 014 | `POST /review`, audit before/after, reviewer fields |
| 015 | `POST /notices/deadline-preview`, `_review-form.tsx` |
| 016 | reading failure path (no fallback), `review_reason`, `read-again` |
| 017 | `admin.py` categories CRUD/reorder, seeded list |
| 018 | `active` flag; outgoing/review accept active only; rows keep FK |
| 019 | `notice_routing_rule`, rules endpoints |
| 020 | `routing.select_rule` specificity + order, default intake team |
| 021 | `pick_from_pool` round-robin/capacity/active, `is_lead`, `team_lead_user_id` |
| 022 | `routing.assign_owner` + `alerts.alert`, email `Notification` outcome |
| 023 | `POST /acknowledge` (user, time, channel) |
| 024 | `run_ack_watch` reminder |
| 025 | `run_ack_watch` escalation to lead |
| 026 | list `unacknowledged` filter + `waiting_minutes`, summary count |
| 027 | `notice_deadline.kind` |
| 028 | `deadlines.count_deadline` |
| 029 | `source_label` NOT NULL + CHECK |
| 030 | `needs_confirmation`, `ck_notice_deadline_confirmer`, confirm endpoint |
| 031 | `run_deadline_reminders` stage stamp per deadline |
| 032 | `recount_after_anchor_change` (supersede + reconfirm) |
| 033 | `upsert_hearing_deadline` supersede |
| 034 | reminder query excludes responded/closed |
| 035 | `POST /draft-reply` (never sends) |
| 036 | `POST /response` |
| 037 | `POST /escalate` → intake request |
| 038 | `POST /not-ours` (reason required) |
| 039 | `POST /move-to-intake` |
| 040 | `close` stamps once, 409 after |
| 041 | `status` / `closure_reason` CHECKs |
| 042 | `POST /reassign` + `reassigned` event (from/to/who/when) |
| 043 | `POST /outgoing`, `mark-sent`, routing excludes filer |
| 044 | `NoticeListParams` filters + FTS |
| 045 | tabs/summary/`NoticeRow`, `_notice-table.tsx` |
| 046 | `GET /notices/reports`, `reports.py` |
| 047 | soft delete only, legal hold 409 + audit, `closed_at` kept, no prune job |
| 048 | `notice.court_case_id` (1 case : N notices), unlinked notices fully usable |
| 049 | `court_level` incl. TRIBUNAL; link only via candidates; typed tribunal 422 |
| 050 | `ecourts_supreme_court_matching=False` → `unavailable`, person link via search |
| 051 | `matching` CNR path with refresh-onboard |
| 052 | `matching` case-number path |
| 053 | `matching` party-name path (aliases, level, year ± 1) |
| 054 | court not recognised → `needs_confirmation` |
| 055 | `court_match_method` + panel `match` |
| 056 | Confirm match page, `search`/`link`/`leave-unlinked` |
| 057 | `link`/`unlink` events + audit history |
| 058 | auto-link only in the three exact-one rules |
| 059 | `CourtPanel` + `_court-panel.tsx` |
| 060 | `CourtValue.label` / `label_text` rules |
| 061 | `official_portal_url` (`policy.OFFICIAL_PORTALS`) |
| 062 | `available=false`; `service_details` null when absent |
| 063 | `POST /court/refresh` 5/h, 429, run outcome polling |
| 064 | court routes use `get_visible_notice` |
| 065 | `legal_entity.aliases` via `/legal-entities` (admin) |
| 066 | `sync.check_frequency` + `schedule_due_checks` |
| 067 | final checks 7/30, `stopped_reason` |
| 068 | tick refresh→poll→read→diff; active-run unique index; single-flight; rate caps |
| 069 | `ProviderCase` fields stored on `court_case` + `record` |
| 070 | `court_case_change` (old, new, provider_updated_at, fetched_at) |
| 071 | alert kinds hearing/order/status/stage only |
| 072 | `alerted_at` + `alerts.alert` key dedupe |
| 073 | `apply_case_record` → `upsert_hearing_deadline` |
| 074 | `court_sync_run` + `court_case_change` kept forever, `last_success_at` |
| 075 | failures never touch `record`/values |
| 076 | `CaseNotFound` → refetch → not_verified + alert |
| 077 | `consecutive_failures` ≥ 3 → not_verified + alert |
| 078 | RateLimited wait; OutOfCredits admin alert + stale; AuthFailed block |
| 079 | `FormatChanged` → rollback per case + admin alert |
| 080 | `notice_court_fact` + labels + replacement; stale thresholds |
| 081 | `court_provider_call` ledger |
| 082 | `PATCH /notices/court/settings` |
| 083 | `spend.check_spend_thresholds` once per (month, pct), no throttling |
| 084 | `GET /notices/court/admin`, `_court-data.tsx` |
| 085 | `MockCourtProvider`, `MOCK_ECOURTS` forced in tests + dev |
| 086 | `orders.fetch_new_order_texts` + `notice_order_deadline_agent` |
| 087 | `create_order_deadline` (unconfirmed, immediate reminders) |
| 088 | text unavailable → owner alert, no deadline |
| 089 | `discovery.run_discovery` (phrase, newest, 30 days) |
| 090 | skip linked/dismissed; `matched_name`/`matched_party`/`similar_name` |
| 091 | accept → `register_notice` no category → Needs review |
| 092 | dismiss + `uq_candidate_discovery` |
| 093 | discovery only writes candidates |
| 094 | discovery uses `CourtCalls` (gate + ledger) |
| 095 | `court_sync_enabled=False` default; `get_court_provider()` None; Not verified labels |
| 096 | env-only switch, `record_gate_state` audit, no API switch |
| 097 | `CourtAdminOverview.gate.warning`, `_court-data.tsx` MessageBar |
| 098 | gate + `MOCK_ECOURTS`/sandbox base URL in dev; mock bypasses nothing in prod |
| 099 | detail page tree + `allowed_actions` |
| 100 | review page + `_review-form.tsx` preview |
| 101 | match page |
| 102 | `_notice-routing.tsx` |
| 103 | `EmptyState` on every list/queue |

## Addendum A1 — Search names (spec Amendment A1, FR-104…FR-110)

Status of this addendum: built directly at the user's request (2026-11-30); this section records what was done.

### API (notices router, static paths declared before `/{notice_id}`)

| # | Method | Path | Permission | Request | Response | Errors |
|---|---|---|---|---|---|---|
| 53 | GET | /notices/search-names | R | — | 200 `SearchNamesEntity[]` (active legal entities, by name) | 403 |
| 54 | POST | /notices/search-names/resolve | R | `{name: str (1–200)}` | 200 `{entity: SearchNamesEntity \| null, normalized: str}` | 403, 422 |
| 55 | POST | /notices/search-names/entities | U | `{name: str (1–200)}` | 201 `SearchNamesEntity` | 403, 409 (an entity with that normalized name exists), 422 |
| 56 | POST | /notices/search-names/{entity_id}/suggest | R | — | 200 `AliasSuggestions` | 403, 404 |
| 57 | PUT | /notices/search-names/{entity_id} | U | `{aliases: str[]}` | 200 `SearchNamesSaved` | 403, 404, 422 (same rules as `parties.service.clean_aliases`) |

R = `notice:read`, U = `notice:update` (the legal team; admins hold both). Screen guard `_NOTICES_VIEW` on reads, `_NOTICES_EDIT` on 55/57.

Models (Pydantic in `app/notices/schemas.py`, mirrored exactly in `frontend/src/lib/types.ts`):
- `SearchNamesEntity { id: string; name: string; aliases: string[]; updated_at: string }`
- `AliasSuggestion { name: string; source: "rule" | "ai"; note: string | null }`
- `AliasSuggestions { entity_id: string; suggestions: AliasSuggestion[]; ai_available: boolean; ai_message: string | null }` — rule suggestions first, then AI ones; never includes the entity's own name or names already saved (case-insensitive).
- `SearchNamesSaved { entity: SearchNamesEntity; added: string[]; removed: string[]; search: { ran: boolean; reason: string | null; found: number } }` — `ran=false` with reason "Court data is switched off" / "No new names" / provider error sentence.

### Backend
- `app/notices/search_names.py` (new): `list_entities`, `normalize_entity_name` (reuse `checks.normalize_entity_name`), `resolve(name)`, `create_entity(name)` (via `parties.service.create`, kind legal entity; audited there), `rule_variants(name)` (pure: suffix swaps Pvt Ltd ↔ Private Limited ↔ Pvt. Ltd. ↔ P. Ltd, Ltd ↔ Limited, LLP ↔ L.L.P., "&" ↔ "and", with/without dots and "The", collapsed spaces; deduped, ≤ 20), `suggest(entity)` (rule variants + AI agent; AI failure → `ai_available=false` with a plain message, rule variants still returned), `save(entity, aliases)` (via `parties.service.update` so validation + audit are the same as Admin; then, if any name was added, calls `court.discovery.discover_entity(db, org_id, entity_id, names=added)` (lazy import; written by T025) unless the gate is off; returns `SearchNamesSaved`).
- AI agent `entity_alias_agent@1.0.0` (standalone pattern like the notice agents): `agent_catalog` entry, gateway call shape `("suggest_entity_aliases", 400)`, `_AGENT_OUTPUT_MODELS` → `EntityAliasOutput { aliases: [{name: str (≤200), note: str|null}] (≤15) }` in `app/ai/schemas.py`, prompt `_ENTITY_ALIAS_AGENT` (list other ways Indian courts and filings may write this company name — abbreviations, short forms, with/without suffix — never invent unrelated companies; output names only), `UNTRUSTED_INPUT_GUARD`, mock payload returning two deterministic aliases.
- Routes 53–57 added to `app/notices/routes.py` (thin).
- T025's discovery must expose `discover_entity(db, org_id, entity_id, *, names) -> int` (number of new candidates) — the same search rules as the daily run, restricted to the given names.

### Frontend
- `frontend/src/lib/types.ts` + `endpoints.ts`: the four models above; `noticesApi.searchNames.{list, resolve, createEntity, suggest, save}`.
- `notices/_search-names-drawer.tsx` (new): Modal (size lg) "Search names". Top: entity list (name + chips of current names, "Edit"). "Add or find an entity" input → resolve → existing entity selected, or "Add <name> as a new legal entity" button. Selected entity view: current names as removable chips; "Suggest names" → checklist of suggestions with a small "Rule"/"AI" badge and note; free-text "Add a name"; message when AI unavailable; Save → toast with "Added N names. Searched eCourtsIndia: N possible cases found" (or the reason no search ran) + link to Possible new cases.
- `notices/page.tsx`: header button "Search names" (outline, `Tags` icon) shown when `viewer.can_see_all`; opens the drawer.

### Tasks (added to tasks.md)
T042 backend (search_names.py, routes 53–57, AI agent + mock, schemas, `test_notice_search_names.py`) — runs now. T043 frontend (types, endpoints, drawer, header button, `_search-names-drawer.test.tsx`) — after T042's schemas freeze (it uses this addendum's models). T025 gains `discover_entity` + AC-090 test.

### As built (2026-11-30)
- **Done:** T042 (backend) and T043 (frontend), built directly at the user's request. 9 backend tests + 3 frontend tests pass; ruff and typecheck clean.
- **Backend:** `app/notices/search_names.py`; routes 53–57 in `app/notices/routes.py` (reads `notice:read` + VIEW screen, writes `notice:update` + EDIT screen); request bodies `NameBody {name}` and `SearchNamesSave {aliases}`; AI agent `entity_alias_agent@1.0.0` (≤ 15 aliases, `EntityAliasOutput`); saves go through `parties.service.update` (same validation + `legal_entity.updated` audit as Admin). `resolve` returns `entity=null` when two or more entities share the normalized name, so a person picks.
- **Rule variants:** e.g. "ABC India Pvt Ltd" → "ABC India Private Limited", "ABC India Pvt. Ltd.", "ABC India P. Ltd"; "Tata & Sons Ltd" → "Tata and Sons Limited"; "The Acme Ltd" → "Acme Ltd"; dotless forms; at most 20.
- **Frontend:** "Search names" header button (only when `viewer.can_see_all`) opens `_search-names-drawer.tsx`. After a save a success bar links to `/notices?tab=possible_cases` (the toast holds plain text only).
- **Immediate search:** calls `court.discovery.discover_entity` lazily. Until T025 writes it, a save reports "The new-case search is not available yet"; after T025 it runs one search per new name.
- **Not covered by tests yet:** the 403 for users without `notice:read` / `notice:update` (only 401 is tested), and a real `discover_entity` call (comes with T025).

## Fixes after QA (2026-12-01)
Done directly at the user's request after `verification.md` (findings F1–F3):
- **F1 stale court data warning:** `NoticeSummary.court_stale: int` = distinct linked court cases behind the viewer's visible, not-closed notices with `sync_state` stale / failing / not_verified (`NoticesService.summary`). The Notices list shows a warning bar when it is above 0 (singular/plural; "View court data" link for admins → `/admin`, which can't open the Court data tab directly yet).
- **F2 live eCourtsIndia check:** 3 real calls with the dev key (status, one search, one case). 7 parser mismatches fixed in `integrations/ecourts.py`: case body nested under `data.courtCaseData` + `entityInfo`; parties are flat name lists (`petitioners[]` / `respondents[]`); hearings from `historyOfCaseHearings` (+ `businessOnDateEntries`); orders from `interimOrders` / `judgmentOrders`; case number from `registrationNumber`; stage from `purpose`; `provider_updated_at` from `entityInfo.dateModified`; refresh status `NOT_REQUESTED` → failed; filing year from `filingDate`. The vendor returns no court level, so `derive_court_level(code, name)` infers SC / HC / TRIBUNAL / DC from the court code and name. Raw responses were deleted afterwards. Still unverified (marked `live-key:`): order download path/format, tribunal bodies, transfers/notices arrays, search filter parameter names other than `litigants`/`pageSize`, refresh/bulk-refresh endpoints and their other status words, and the court-code table beyond the codes seen.
- **F3:** Search names routes return 403 without `notice:read` (reads) / `notice:update` (writes) — tested.
- Checks after the fixes: 341 feature tests pass, ruff clean, frontend typecheck clean, 28 notices/admin tests pass.

## Redesign of the Notices module (2026-12-01)
Built directly at the user's request ("the UI/UX is not good, redesign the whole notice module"; then "add a dashboard page with graphs" and "identify who raised the notice, we or the opposite party"). Approved design: Design canvas https://claude.ai/artifact/HLBdANAdBYsG8vBKxpc2wf. Tasks T045–T051 (status/board.md).
- **Navigation:** the module has three sections, `NoticesNav` (`notices/_nav.tsx`, `LinkTabs` added to `ui.tsx`): **Dashboard** `/notices` (opens first) · **Register** `/notices/register` · **Triage** `/notices/triage?queue=needs_review|confirm_match|possible_cases` (only `can_see_all`). `/notices/reports` redirects to `/notices`; old `/notices?tab=…` / filter links redirect (`_links.ts` `legacyTarget`).
- **Who raised it:** `direction` received = "Raised by them", sent = "Raised by us" (`RAISED_BY_LABEL/CLASS` in `shared.ts`; colour tokens `us`, `us-subtle`, `us-series` in globals.css + tailwind config; chart pair brand-600 / us-series validated colour-blind safe). Shown as a chip on every register row, in the notice header ("The other side raised it: … / We raised it: …"), as a Register filter and a Dashboard filter + chart split.
- **Dashboard:** new `GET /notices/dashboard?months=3|6|12&legal_entity_id&direction` → `NoticeDashboard` (`reports.build_dashboard`; by_month received/sent, raised totals, deadlines_by_week overdue + 4 weeks, open_by_category, open_by_owner, ack_median_by_month; same visibility as reports; read-only). Page: 5 tiles, 5 charts (plain divs/SVG, hover values, aria summaries), hearings + not-acknowledged lists, and every other reports section as a card only when it has data.
- **Register:** attention pills (Overdue, Due in 7 days, Not acknowledged, Unassigned, Court data out of date, Needs review link), Open/Closed/All, search, team, raised-by, advanced filters; columns Notice · Next step (`nextStep(row)` in shared.ts) · Due · Owner · Court case · Status. Backend additions: `NoticeRow.counterparty_name`, list params `unassigned` / `court_stale`, `NoticeSummary.unassigned` (shared `COURT_STALE_STATES`).
- **Triage:** queue switch; needs-review / confirm-match tables with failed-check chips; possible new cases with party clamp (+N more, our party always visible), exact/similar + entity pills (page-scoped), multi-select dismiss (loops the per-case call).
- **Notice page:** header with raised-by line, 2 visible actions + More menu (only `allowed_actions`; legal hold added — the backend route existed, no UI before), next-step banner with one primary button (`pickStep`; never "Reading…" without a document), tabs Overview · Document · Court case · Activity; key facts with source lines; court tab with one sync bar and missing fields folded into one "Not in the court record yet" line; "No owner yet" instead of "Not acknowledged" for unowned notices.
- **Fix checks / Confirm match:** checks strip, source beside the grouped form, each failed check's message under its field, "Confirm and route" moves to the next notice in the queue; Attach the notice document (`noticesApi.attach`). Match page compares notice vs court record per detail (Same / Differs / Cannot tell).
- Known limits: no list sort param (sort select dropped); triage "Came in" shows direction + date (`NoticeRow` has no source); possible-cases pills count only the loaded page; Tailwind config changes need `docker compose restart frontend`.
- Checks: frontend typecheck clean, 2216 vitest pass; 408 notice/court/eCourts pytest pass; ruff clean; screens checked in the browser.

## Addendum A2 — Simplified module: entities first, workflow-driven case page, who raised it, Ask Legal

Addendum status: **APPROVED** (design approved by the user 2026-12-01, "build it"; the design files are
`notices-design/project/{Entities,Main,NewCases,Notices,CaseCheck,Detail,Court,AskLegal}.dc.html`).
**Q2 resolved 2026-12-01: option C** (the notice tracks its own pinned copy of its workflow's steps; the engine is untouched). T053 and T057 build it.

### A2.0 What changes, in one screen

| User decision | Designed as | Tasks |
|---|---|---|
| D1 three sections | Home `/notices` · All notices `/notices/register` (path kept, label changes) · Entities `/notices/entities`. Triage, Fix checks, Confirm match pages become redirects. Dashboard + Reports fold into Home (Home shows tiles, the against-us/by-us month chart and Coming up; every other chart and report card sits in a collapsed **"More numbers"** section at the bottom of Home, with the old period / entity / raised-by filters). | T058, T059, T060 |
| D2 Entities | One page over the existing Search-names API + one overview endpoint (counts, last search, 30-day cost, search status) + "Search courts now". Suggestions gain a `court` source (how courts already wrote the name) and a `preselected` flag. Admin → Parties is untouched. | T055, T061 |
| D3 who raised it | Stored `notice.raised_by` us/them + `raised_by_source` auto/person + `raised_by_reason`. Code decides from OUR party's side in the court record (or the notice's parties), else from direction. A person's choice sticks; sending `null` hands it back to Aegis. Replaces every direction-based "raised by" label, filter and chart split. | T052, T054, T058–T062 |
| D4 notices on the Workflows builder | Notice workflows are ordinary `workflow` rows (Used for = "Notice · filed against us / by us", optional "category is/is not"), edited in Admin → Workflows. The notice pins its workflow's steps; the tracker is derived from notice facts that already exist plus two new event kinds. **See A2.3 and Q2 — the engine is not reused for the run.** | T053, T057, T063, T064 |
| D5 check + confirm match inside the case | "What Aegis read" panel has a check mode (problem fields marked, who-raised-it switch, add-as-alias offer); Court record tab carries the candidates and the per-detail comparison. Same backend calls as today (`POST /review`, court link / leave-unlinked). | T062 |
| D6 Ask Legal | Legal requests tab: form → `POST /notices/{id}/legal-requests` files a Legal Intake request of type **"Litigation Support"**, linked by a new `intake_request.notice_id` column, carrying the notice's documents, reading, court record and deadlines; the notice stays open. A seeded "Litigation Support" workflow is pinned to that type and starts by itself. | T052, T056, T063 |
| D7 case page | Header chip + one sentence · tracker with "Now:" line and one primary button · tabs Notice document (viewer beside "What Aegis read", page refs, confidence) · Court record (summary block first, hearings with orders in one timeline, latest changes, correction) · Activity · Legal requests. | T062, T063 |

### A2.1 Data model (two migrations, on head `0085_notice_assigned_perm`)

`docker compose exec backend alembic heads` → `0085_notice_assigned_perm (head)` on 2026-12-01.

**`0086_notice_simplified`** (22 chars; down_revision `0085_notice_assigned_perm`) — T052:

| Table | Column / object | Type | Constraint / index | Backfill |
|---|---|---|---|---|
| `notice` | `raised_by` | `VARCHAR(4) NOT NULL server_default 'them'` | `ck_notice_raised_by`: `raised_by IN ('us','them')` | `'us'` where `direction='sent'`, else `'them'` |
| `notice` | `raised_by_source` | `VARCHAR(6) NOT NULL server_default 'auto'` | `ck_notice_raised_by_source`: `IN ('auto','person')` | `'auto'` |
| `notice` | `raised_by_reason` | `VARCHAR(300) NULL` | — | `'We sent this notice.'` / `'We received this notice.'` |
| `notice` | index | — | `ix_notice_org_raised_by (org_id, raised_by)` | — |
| `notice_document` | `page_map` | `JSON NULL` | — (`{"1": {"start": 0, "end": 812}, …}` offsets into `extracted_text`, from `_resolve_extracted_text(...).page_map`, which `reading._read_documents` already receives) | none (old documents: no page refs) |
| `intake_request` | `notice_id` | `VARCHAR(36) NULL` | FK `fk_intake_request_notice_id` → `notice.id ON DELETE SET NULL`; `ix_intake_request_notice_id` | `UPDATE intake_request r SET notice_id = n.id FROM notice n WHERE n.intake_request_id = r.id` (escalated / moved-to-intake requests join the list) |
| `court_provider_call` | `legal_entity_id` | `VARCHAR(36) NULL` | FK → `legal_entity.id ON DELETE SET NULL`; `ix_court_provider_call_legal_entity_id` | none (cost per entity counts from now) |

Downgrade drops the indexes, constraints and columns in reverse. Org scoping: every new column sits on
an org-scoped table; queries filter `org_id` as before. Models: `Notice` (`raised_by`, `raised_by_source`,
`raised_by_reason`, `_chk(...)` + index in `__table_args__`; constants `RAISED_BY = ("us","them")`,
`RAISED_BY_SOURCES = ("auto","person")`), `NoticeDocument.page_map`, `IntakeRequest.notice_id`,
`CourtProviderCall.legal_entity_id`. **`IntakeRequest.notice_id` must be declared
`ForeignKey("notice.id", ondelete="SET NULL", use_alter=True, name="fk_intake_request_notice_id")`**:
`notice.intake_request_id` already points the other way, and `create_all` (the exam DB) cannot order a
cycle without `use_alter`. No new model, so `backend/app/models.py` is not touched.

**`0087_notice_workflow_pin`** (24 chars; down_revision `0086_notice_simplified`) — T053, **waits for Q2**:

| Table | Column | Type | Constraint / index |
|---|---|---|---|
| `notice` | `workflow_id` | `VARCHAR(36) NULL` | FK → `workflow.id ON DELETE SET NULL`; `ix_notice_workflow_id` |
| `notice` | `workflow_name` | `VARCHAR(160) NULL` | — |
| `notice` | `workflow_steps` | `JSON NULL` | — (pinned copy of `workflow.steps`, like `workflow_run.steps`) |

No backfill: a notice without a pin shows the workflow that would be picked now (read only) and is
pinned at its next check or correction (A2.3).

### A2.2 Who raised it (T054)

`app/notices/raised_by.py` (new):

- `FILER_ROLES = {"petitioner", "complainant", "appellant", "applicant", "plaintiff"}`,
  `OTHER_ROLES = {"respondent", "accused", "defendant", "opposite party"}` (compared lower-cased).
- `decide(*, direction: str, our_names: list[str], parties: list[dict]) -> tuple[str, str]` — pure. Our
  party = a party whose name equals one of `our_names` after `checks.normalize_entity_name` (the same rule
  as `court.matching._matched_party`). Our roles all in FILER_ROLES → `("us", "<Entity> is the <role> in
  the court record.")`; all in OTHER_ROLES → `("them", "<Entity> is the <role>; <first other party> is the
  <their role>.")`; none or mixed → `("us", "We sent this notice.")` if `direction == "sent"` else
  `("them", "We received this notice.")`.
- `refresh(db, notice, *, actor_user_id: str | None) -> None` — no-op when `raised_by_source == "person"`.
  Parties: the linked `CourtCase.parties` when `court_case_id` is set, else `notice.parties`; our names:
  `court.matching._our_names(db, notice)` (entity name + aliases), or every active entity's names when the
  notice has no entity yet. Writes only when the value or reason changes; a change of value records
  `history.record(action="notice.raised_by_decided", kind="raised_by_decided", body=reason,
  before={"raised_by": old}, after={"raised_by": new})`. No commit.
- `set_by_person(db, notice, value: str | None, *, actor_user_id: str) -> None` — `value` us/them: source
  `person`, reason `"Set by <full name>."`; `None`: source `auto`, then `refresh`. Records
  `notice.raised_by_changed` (kind `raised_by_changed`, before/after value + source). No commit.
- `if __name__ == "__main__":` `--backfill` re-decides every `auto` notice that has a court case or roled
  parties (one commit per 200). Run once by hand after deploy (`docker compose exec backend python -m
  app.notices.raised_by --backfill`); the migration's direction-based value is right for every letter.

Call sites: end of `registration.register_notice` (before its commit); start of `checks.settle_review`
(runs after reading, after court matching, after a re-check); `service.review` and `service.patch` when
the payload carries `raised_by` (→ `set_by_person`); `court.service.link` / `unlink` (T055 — directly, or
by confirming they reach `settle_review`). Not hooked (ponytail): a court-record sync that changes the
parties of an already-linked case; the next check or a person corrects it.

### A2.3 Notices on the Workflows builder — the engine finding (Q2)

**What a run attaches to today.** `workflow_run.request_id` is `NOT NULL` (FK `intake_request`); a run
is an intake request walking a workflow, optionally with a contract. `app/workflows/service.py` (2,608
lines) reads `run.request_id` 82 times: skip conditions read the request's answers, every timeline write
is `resource_type="intake_request"`, `_assign_step` falls back to the request's owner, the Approval step
goes through `approval_bridge.submit_request_for_approval` (an `ApprovalRequest` row carries only
`intake_request_id` / `contract_id`), completion finalizes or closes the request, and every run route
authorizes through the request (`intake:read`). Fifteen modules use `WorkflowRun`.

**Options and their honest cost.**

| | How | Cost | Risk |
|---|---|---|---|
| A. Carrier request (the `file_request_for_contract` pattern) | Each notice files a hidden intake request (`source="notice"`) and runs the engine unchanged | 0 engine changes, but the request must be hidden from ~28 intake list/count queries in 14 files (Legal Intake lists, console, SLA sweeps, team load in `pick_from_pool`, My work, assistant tools); approvals open on a request page the notice owner may not see; notice owners need `intake:read` to complete steps | Hidden requests leak into counts, SLA escalations and team load; a second "request" per notice beside the Ask Legal one |
| B. Run attached to a notice | `workflow_run.request_id` nullable + `notice_id`; a notice-specific executor branch | Guards on the request-only paths in the engine (completion, finalize, cancel, comments, return, resume sweep, serialize, routes); a new approval subject for notices (`ApprovalRequest` has no notice column) | Changes the most-tested module in the app; regressions in contract workflows |
| **C. Builder-defined, notice-driven tracker (recommended)** | Notice workflows are `workflow` rows the builder edits; the notice pins the steps (`0087`); each step's state is worked out on read from facts the notice already records; people complete task/approval steps through one notices endpoint | ~70 lines in `workflows/service.py` (validate notice criteria/steps, `select_notice_flow`, `start_flow` refuses notice workflows), `notices/workflow.py` (~220 lines), builder UI (type options, step palette, "Completes when"), 1 migration (3 columns) | Low: the engine executor is untouched |

What C gives up (say it in the UI copy, not hidden): notice steps get no engine SLA escalation (the notice
module's acknowledgement reminders and deadline reminders still run), no parallel or "only when" steps,
and an approval is a recorded decision by a member (or lead) of an IntakeTeam — it is not an
`ApprovalRequest`, so it does not appear on the Approvals page. **Q2 asks the user to pick; T053/T057 are
written for C.** The frontend contract (`NoticeWorkflowView`, the step endpoint) is the same under A, B or C,
so frontend tasks do not wait.

**C in detail (T057).**

- **Builder rules** (`workflows/service.py`):
  - `_clean_criteria`: a `used_for` entry with `form == "notice"` must be the only entry;
    `agreement_type ∈ {"them", "us", null}` (null = either); conditions only
    `{field: "category", op: "is"|"is_not", value: <active notice_category.key in this org>}`;
    anything else → 422 `"Notice workflows can only be chosen by who raised the notice and its category."`.
    `_clean_conditions` is not called for notice workflows.
  - `_clean_notice_steps(steps)` (called by `create_flow` / `update_flow` when the cleaned criteria is a
    notice workflow, after `_clean_steps`): types `ai_task` (a **system step**: `config.notice_step` ∈
    `NOTICE_STEP_KEYS`, no `agent`), `human_task` (a **task**), `approval`; no `parallel`, no `cond`; at
    least one step. Violations → 422 with the step name.
  - `select_notice_flow(db, *, org_id, raised_by, category_key) -> Workflow | None`: enabled notice
    workflows; rank 2 when `agreement_type == raised_by`, 1 when null; all conditions hold; best = max
    (rank, number of conditions), ties by lowest `eval_order` — mirrors `_pick_used_for`.
  - `start_flow` → 422 `"This workflow is for notices."` for a notice workflow; `intake.flow_agent.flow_catalog`
    skips notice workflows (never suggested for a request). `used_for_clash` already works for them.
- **System step keys** (`NOTICE_STEP_KEYS`) and when each is done — read from existing columns/events only:

| key | done when | who / when shown | otherwise |
|---|---|---|---|
| `received` | always | source label ("Court search", "Upload", "Mailbox", "Recorded by X") · `created_at` | — |
| `ai_read` | `review_state != "reading"` | "Aegis" · `reading.read_at` | skipped "No document to read" when the notice has no document |
| `check_details` | `review_state ∈ {passed, reviewed, not_applicable}` | reviewer name, else "Aegis" · `reviewed_at`, else the last `checks_passed` event | — |
| `assign` | `owner_user_id` set | owner + "· rotation" when `routed_via == "rotation"` · `routed_at` | — |
| `acknowledge` | `acknowledged_at` set | owner · `acknowledged_at`; due `ack_due_at` | — |
| `notice_sent` | `direction == "sent"` and `status != "draft"` | — · the `marked_sent` event | skipped "Not an outgoing notice" when received |
| `response_recorded` | `responded_at` set | `responded_by` · `responded_at`; due = next live deadline | — |
| `hearings` | linked case `disposed_on` set | "Court record" · `disposed_on`; due = case `next_hearing_date` | skipped "No court case linked" when `court_case_id` is null |
| `close` | `status == "closed"` | `closed_by` · `closed_at` | — |

- **Tasks and approvals.** Done = the latest `step_completed` event for the step id is newer than the
  latest `step_returned` event for it. Who: task → `config.assignee_user_id` when `assign_by` is "Specific
  person", the lead (`IntakeTeamMember.is_lead`) of `config.team_id` (else the notice's team) when
  `assign_by` contains "head", else the notice owner. Approval → the lead of that team when `assign_by`
  contains "head", else every active member of it; if nobody resolves, holders of `notice:update`. Due =
  previous step's done time + `config.sla_hours` when set.
- **States.** Walk the steps; each is `done` / `skipped` by the table above; the first that is neither is
  `now`; the rest `next`.
- **`now.action`** (server-decided, `can_act` from the viewer — the UI never decides): `check_details` →
  `review` (`can_act` = "review" ∈ allowed_actions); `assign` → `reassign`; `acknowledge` → `acknowledge`;
  `notice_sent` → `mark_sent`; `response_recorded` → `record_response`; `hearings` → `open_court`
  (`can_act` true); `close` → `close`; task → `complete_step`; approval → `approve_step`; `received` /
  `ai_read` → null. Task `can_act` = the resolved person, the owner, or `notice:update`; approval `can_act`
  = a resolved approver.
- **Pinning** — `notices/workflow.py::attach(db, notice)`: picks `select_notice_flow(raised_by,
  category.key)`; same id as pinned → nothing; else, when the notice has no `step_completed` event, pins
  `workflow_id` / `workflow_name` / `workflow_steps` and records `notice.workflow_set` (kind `workflow_set`,
  body `"Workflow: <name>"`). After the first completed step the pin never changes. Called at the end of
  `raised_by.refresh` / `set_by_person` (one line each) and in `service.review` / `service.patch` /
  `create_outgoing` when the category changes. A notice with no pin reads the would-be pick, unpinned.
- **Completing a step** — `notices/workflow.py::complete(db, user, notice, step_id, payload)`: step must
  be `now` (409 `"That step is not the current one."`); task needs `decision == "done"`, approval needs
  `approve` or `reject` (422 otherwise); `reject` needs a note of 3+ characters (422) and an earlier task
  to send back to (422 `"There is no earlier task to send this back to."`); not `can_act` → 403 `"Only the
  person this step is assigned to can do this."`. Writes `notice.step_completed` (kind `step_completed`,
  data `{step_id, step_name, decision, note}`) or, for reject, `notice.step_returned` (kind `step_returned`,
  data `{step_id: <earlier task id>, from_step_id, note}`). When the next current step is an approval, each
  resolved approver gets one in-app notice via `notifications/once.py::notify_once` (event
  `notice.approval_requested`, key `"{notice_id}:{step_id}:{count of step_returned events}"`, body = notice
  ref + subject, link `/notices/{id}`).
- **Seeded starters** (`workflows/builtin.py`, appended to `BUILTIN_FLOWS`, added by "Seed defaults";
  team keys resolved by `seed_builtin_flows`; stages filled by `stages.infer`):

| Workflow (eval_order) | Used for | Steps (type · `notice_step` / config) |
|---|---|---|
| Notice — filed against us (60) | `{form: "notice", agreement_type: "them"}` | Received (sys · received) → AI reads (sys · ai_read) → Check details (sys · check_details) → Assign (sys · assign) → Acknowledge (sys · acknowledge) → Prepare reply (task · owner, sla 48) → Approve reply (approval · "Auto — team head" of the notice's team, sla 24) → File / send reply (sys · response_recorded) → Hearings (sys · hearings) → Close (sys · close) |
| Notice — filed by us (61) | `{form: "notice", agreement_type: "us"}` | Recorded (sys · received) → Check details → Assign → Acknowledge → Prepare notice (task · owner, sla 48) → Approve notice (approval · team head, sla 24) → Send notice (sys · notice_sent) → Their reply (sys · response_recorded) → Hearings → Close |

The tracker's empty state (no notice workflow enabled) tells admins to add the starters and offers
**"Add starter workflows"** (`workflowsApi.seedFlows()`, existing, `workflow:create`); others read "No
workflow is set up for notices yet." The case still works without one.

### A2.4 Ask Legal (T056)

- `app/intake/agents.py`: `LITIGATION_SUPPORT = "Litigation Support"` added to `BUILTIN_EXTRA_TYPES` and
  `NON_DRAFTABLE_TYPES` (a request for a reply to a notice is never a contract draft).
- The litigation yield (a type pin never claims a request triage calls litigation) gets one exception, the
  litigation pin itself: `workflows/service.py::_used_for_rank` and `intake/triage_agent.py` (the
  `category == "litigation"` check) skip the yield when `request.type_label == LITIGATION_SUPPORT`.
- `workflows/service.py::pinned_flow_for_type(db, *, org_id, type_label) -> Workflow | None` — the enabled
  workflow whose `used_for` pins that type (public; used by the list endpoint).
- `workflows/builtin.py`: **"Litigation Support"** (eval_order 88, `used_for: [{"type_label": "Litigation
  Support"}]`): Assign a lawyer (task · legal_counsel, "Auto — team head", sla 8) → Prepare the answer
  (task · legal_counsel, "Auto — least-loaded in team", sla 48, instructions "Advise, draft the reply or
  brief counsel, as the request asks. The notice text, what Aegis read, the court record and the deadlines
  are in this request.") → Review (task · legal_counsel, team head, sla 24) → Back to the case (notify,
  "The answer goes back to the notice owner."). Filed requests auto-start it through the existing
  `used_for` path (`_maybe_autostart_workflow`); the engine's `notify_requester` tells the notice owner when
  it completes.
- `NoticesService._file_request(user, notice, *, description, priority, attach=False, type_label=INTAKE_TYPE,
  field_values=None, attachments=())` — new keyword arguments; after `create_request` it sets
  `IntakeRequest.notice_id = notice.id` (every request filed from a notice — escalate and move-to-intake
  included). `attachments` are the user's files (`AttachmentIn`, passed to `RequestCreate.attachments`);
  `attach=True` adds the notice's documents as today.
- `app/notices/legal_requests.py`:
  - `file(db, user, notice_id, payload) -> NoticeLegalRequest`: `_acting` (404 invisible, 403 not
    owner-or-U), `_open_only` (409 closed); `need == "other"` without a 3+ character note → 422 `"Say what
    you need."`. `type_label=LITIGATION_SUPPORT`, subject `"{ref}: {need label} — {notice subject}"[:200]`,
    priority = notice priority or "Medium", `field_values = {"notice_id", "notice_ref", "legal_need",
    "needed_by" (ISO or absent)}`, `attach=True`. Description (plain text, the carry-over):
    `From notice {ref} ({Filed against us|Filed by us}): {subject}` / need + needed by / the person's note /
    `--- What Aegis read ---` category, our entity, other side, notice date, summary /
    `--- Court record ---` court, case number, CNR, status, stage, next hearing (only when linked) /
    `--- Deadlines ---` each live deadline `due · title · source_label` / `Open the notice:
    {app_base_url}/notices/{id}`. Then (after `create_request` has committed) re-read the notice and
    `history.record("notice.legal_request_filed", kind="legal_request_filed", body="Asked Legal: {need label}
    ({REQ ref})", data={intake_request_id, ref, need})`, commit. The notice's status does not change.
  - `list_for(db, user, notice_id) -> NoticeLegalRequests`: visible notice (404); requests with
    `org_id` and `notice_id`, newest first; `step` = the current step name of the request's open run
    (`get_run_for_request`); `workflow_name` / `workflow_steps` from `pinned_flow_for_type`.
  - Need labels: advice "Advice on what to do", draft_reply "Draft our reply", represent "Represent us at the
    hearing", other "Something else".
- Not built (ponytail): the answer's files are not copied back onto the notice; the tab links to the
  request. The intake request page gets no "from notice" link (the description carries the URL).

### A2.5 Entities and new-case search (T055)

- `app/notices/entities.py`:
  - `overview(db, user) -> NoticeEntitiesOverview`: active `LegalEntity` rows of the org by name;
    `possible_cases` = pending discovery candidates per entity; `last_search.at` = latest discovery
    `court_provider_call.called_at` for the entity, `names` = its discovery calls in the hour before that,
    `found` = its candidates created in the same hour (ponytail: a run is "the hour before the last call");
    `cost_30d_inr` = sum of its discovery calls' `cost_inr` over 30 days; `added_by` from
    `created_by_user_id`. `search.on` = `court_mode() != "off"` and not `is_blocked`; `schedule` = the same
    discovery time `admin_overview` shows (e.g. `"Every day 07:00 IST"`); `reason` when off: `"Court data
    is switched off."` / `"The court data key was refused. An admin must check it."`.
  - `search_now(db, user, entity_id) -> SearchRun`: entity in org (404 `"Legal entity not found"`); off →
    `ran=false` + reason; else `discovery.discover_entity(db, org_id, id, names=[name, *aliases])`; audit
    `write_audit_log(action="legal_entity.court_search", resource_type="legal_entity", after={"found": n})`.
- `court/provider_calls.py`: `CourtCalls(..., legal_entity_id: str | None = None)` written on every ledger
  row; `court/discovery.py` passes `entity.id`.
- `search_names.suggest`: adds `source="court"` suggestions — distinct `matched_party` of that entity's
  discovery candidates not already among its names (normalized), note `"Seen in N court records"`; listed
  first. Every suggestion gets `preselected = False` when its normalized form is one word or shorter than
  6 characters ("would bring in other people's cases"), else True.
- `court/service.py`: `CourtPanel.our_party` = `matching._matched_party(matching._our_names(db, notice),
  case.parties)` (null without a case); link / unlink call `raised_by.refresh` (A2.2); `possible_cases`
  takes `legal_entity_id` and `match` (exact = `similar_name` false) and returns `counts` over all pending
  discovery candidates of the org (unfiltered, so the pills show totals).

### A2.6 API (prefix `/api/v1`; A/R/U/ADM and screen guards as in "Conventions")

| # | Method | Path | Permission | Request | Response | Errors | Router · task |
|---|---|---|---|---|---|---|---|
| 58 | GET | /notices | A + VIEW | `NoticeListParams` (+ `tab` `mine` / `to_check`, `raised_by`, `sort`) | 200 `NoticeListResponse` | 403 (`to_check` without R), 422 | notices · T054 |
| 59 | GET | /notices/summary | A + VIEW | — | 200 `NoticeSummary` (+ fields below) | — | notices · T054 |
| 60 | GET | /notices/dashboard | A + VIEW | `months=3\|6\|12`, `legal_entity_id?`, **`raised_by?`** (replaces `direction`) | 200 `NoticeDashboard` (us/them) | 422 | notices · T054 |
| 61 | PATCH | /notices/{id} | A + VIEW, owner-or-U | `NoticePatch` + `raised_by` | 200 `NoticeDetail` | 403, 404, 409, 422 | notices · T054 |
| 62 | POST | /notices/{id}/review | U + EDIT | `NoticeReviewSubmit` + `raised_by` | 200 `NoticeDetail` | 403, 404, 409, 422 | notices · T054 |
| 63 | GET | /notices/{id} | A + VIEW | — | 200 `NoticeDetail` (+ `raised_by*`, `workflow`, `legal_requests`, reading `page`s) | 404 | notices · T054 |
| 64 | GET | /notices/entities | R + VIEW | — | 200 `NoticeEntitiesOverview` | 403 | court router · T055 |
| 65 | POST | /notices/entities/{entity_id}/search | U + EDIT | — | 200 `SearchRun` | 403, 404 | court router · T055 |
| 66 | GET | /notices/court/possible-cases | R + VIEW | `page`, `page_size`, **`legal_entity_id?`**, **`match?` exact\|similar** | 200 `PossibleCasesResponse` (+ `counts`) | 403, 422 | court router · T055 |
| 67 | GET | /notices/{id}/court | A + VIEW | — | 200 `CourtPanel` (+ `our_party`) | 404 | court router · T055 |
| 68 | POST | /notices/search-names/{entity_id}/suggest | R + VIEW | — | 200 `AliasSuggestions` (`source` + `court`, `preselected`) | 403, 404 | notices · T055 (service only) |
| 69 | GET | /notices/{id}/legal-requests | A + VIEW | — | 200 `NoticeLegalRequests` | 404 | notices · T056 |
| 70 | POST | /notices/{id}/legal-requests | A + VIEW, owner-or-U | `LegalRequestCreate` | 201 `NoticeLegalRequest` | 403, 404, 409 (closed), 413 (files > 40 MB, from intake), 422 | notices · T056 |
| 71 | POST | /notices/{id}/steps/{step_id}/complete | A + VIEW (who may act decided in the service) | `StepCompleteRequest` | 200 `NoticeDetail` | 403, 404 (notice or step), 409 (not current), 422 | notices · T057 |

Static paths stay before `/{notice_id}`; the court router (with rows 64–67) is already included before
the notices router. Every mutation writes audit + `notice_event` through `history.record` (65 writes a
plain audit row on the entity; 70's request also gets `intake.created` from `create_request`). All reads
are org-scoped through `access.visible_filter` / `get_visible_notice`; 64/66 filter `org_id` directly.

### A2.7 Pydantic (frozen; `app/notices/schemas.py` by T054, `app/notices/court/schemas.py` by T055)

```python
# app/notices/schemas.py — additions / changes
from app.intake.schemas import AttachmentIn  # existing: {filename, mime_type, content_b64}

RaisedByLit = Literal["us", "them"]
RaisedBySourceLit = Literal["auto", "person"]
NoticeStepKeyLit = Literal["received", "ai_read", "check_details", "assign", "acknowledge",
                           "notice_sent", "response_recorded", "hearings", "close"]
StepStateLit = Literal["done", "now", "next", "skipped"]
NowActionLit = Literal["review", "reassign", "acknowledge", "complete_step", "approve_step",
                       "mark_sent", "record_response", "open_court", "close"]
LegalNeedLit = Literal["advice", "draft_reply", "represent", "other"]

class NoticeListParams(BaseModel):          # changed fields only
    tab: Literal["open", "needs_review", "confirm_match", "closed", "all", "mine", "to_check"] = "open"
    raised_by: RaisedByLit | None = None
    sort: Literal["newest", "deadline", "priority"] = "newest"   # deadline = next live due date, nulls last
    # direction stays accepted (old links) but the UI no longer sends it

class NoticePatch(BaseModel):               # + ; null = hand the decision back to Aegis
    raised_by: RaisedByLit | None = None
class NoticeReviewSubmit(BaseModel):        # + ; same meaning
    raised_by: RaisedByLit | None = None

class StepCompleteRequest(BaseModel):
    decision: Literal["done", "approve", "reject"] = "done"
    note: str | None = Field(None, max_length=2000)

class LegalRequestCreate(BaseModel):
    need: LegalNeedLit
    note: str | None = Field(None, max_length=5000)
    needed_by: date | None = None
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=5)

class NoticeRow(_Out):                      # + (NoticeDetail inherits)
    raised_by: RaisedByLit
    raised_by_source: RaisedBySourceLit
    raised_by_reason: str | None

class RaisedCounts(_Out):                   # replaces DashboardRaised
    us: int
    them: int
class DashboardMonth(_Out):                 # received/sent -> us/them
    month: str
    us: int
    them: int
class NoticeDashboard(_Out):                # raised: RaisedCounts (rest unchanged)
    raised: RaisedCounts

class NoticeSummaryTabs(_Out):              # +
    mine: int                               # open notices the viewer owns
    to_check: int | None                    # needs_review + confirm_match; None without notice:read
class NoticeNextHearing(_Out):
    hearing_on: date
    notice_id: str
    ref: str
    court_name: str | None
class NoticeSummary(_Out):                  # +
    open_raised: RaisedCounts               # open notices by who raised them
    hearings_this_month: int                # live hearing deadlines, today .. end of this month
    next_hearing: NoticeNextHearing | None  # earliest live hearing deadline from today

class AiSuggestion(_Out, Generic[T]):       # + page where code found the words (PDF page_map), else None
    page: int | None = None
class NoticeReadingDeadline(_Out):          # + page of the quote
    page: int | None = None

class NoticeWorkflowStep(_Out):
    id: str
    name: str
    kind: Literal["system", "task", "approval"]
    notice_step: NoticeStepKeyLit | None
    state: StepStateLit
    who: str | None
    done_at: datetime | None
    due_at: datetime | None
    note: str | None                        # e.g. "No court case linked", "Sent back: <note>"
class NoticeWorkflowNow(_Out):
    step_id: str
    action: NowActionLit | None
    can_act: bool
class NoticeWorkflowView(_Out):
    workflow_id: str | None
    workflow_name: str | None
    steps: list[NoticeWorkflowStep]         # [] when no notice workflow exists
    now: NoticeWorkflowNow | None
class NoticeDetail(NoticeRow):              # +
    workflow: NoticeWorkflowView            # T054 returns the empty view until T057
    legal_requests: int                     # intake requests with notice_id = this notice

class NoticeLegalRequest(_Out):
    id: str
    ref: str
    subject: str | None
    need: LegalNeedLit | None               # None for escalations / moves from before A2
    needed_by: date | None
    status: str
    stage: str
    step: str | None
    owner: NamedRef | None
    submitted_at: datetime
class NoticeLegalRequests(_Out):
    items: list[NoticeLegalRequest]
    workflow_name: str | None
    workflow_steps: list[str]

class AliasSuggestion(BaseModel):           # changed
    name: str
    source: Literal["rule", "ai", "court"]
    note: str | None = None
    preselected: bool = True

class EntitySearchStatus(_Out):
    on: bool
    schedule: str
    reason: str | None
class EntityLastSearch(_Out):
    at: datetime
    names: int
    found: int
class NoticeEntity(_Out):
    id: str
    name: str
    aliases: list[str]
    updated_at: datetime
    added_by: NamedRef | None
    possible_cases: int
    last_search: EntityLastSearch | None
    cost_30d_inr: float
class NoticeEntitiesOverview(_Out):
    search: EntitySearchStatus
    entities: list[NoticeEntity]
# SearchRun (A1) is reused as-is: {ran: bool, reason: str | None, found: int}
```

```python
# app/notices/court/schemas.py — additions (T055)
class EntityCount(_Out):
    legal_entity: NamedRef | None
    count: int
class PossibleCaseCounts(_Out):
    total: int
    exact: int
    similar: int
    by_entity: list[EntityCount]
class PossibleCasesResponse(_Out):          # + counts
    counts: PossibleCaseCounts
class CourtPanel(_Out):                     # + the party in the record that is us
    our_party: str | None
```

### A2.8 TypeScript (frozen; `frontend/src/lib/types.ts`, T058 — copy exactly)

```ts
export type NoticeRaisedBy = "us" | "them";
export type NoticeRaisedBySource = "auto" | "person";
export type NoticeTab = "open" | "needs_review" | "confirm_match" | "closed" | "all" | "mine" | "to_check"; // replaces
export type NoticeSort = "newest" | "deadline" | "priority";
export type NoticeStepKey =
  | "received" | "ai_read" | "check_details" | "assign" | "acknowledge"
  | "notice_sent" | "response_recorded" | "hearings" | "close";
export type NoticeStepState = "done" | "now" | "next" | "skipped";
export type NoticeNowAction =
  | "review" | "reassign" | "acknowledge" | "complete_step" | "approve_step"
  | "mark_sent" | "record_response" | "open_court" | "close";
export type LegalNeed = "advice" | "draft_reply" | "represent" | "other";

// NoticeRow: add
//   raised_by: NoticeRaisedBy; raised_by_source: NoticeRaisedBySource; raised_by_reason: string | null;
// NoticeListParams: add  raised_by?: NoticeRaisedBy; sort?: NoticeSort;   (direction? stays)
export interface NoticeDashboardParams { months?: 3 | 6 | 12; legal_entity_id?: ID; raised_by?: NoticeRaisedBy } // replaces
export interface RaisedCounts { us: number; them: number }
// NoticeDashboard: by_month: { month: string /* YYYY-MM */; us: number; them: number }[]; raised: RaisedCounts;
// NoticeSummary.tabs: add  mine: number; to_check: number | null;
// NoticeSummary: add  open_raised: RaisedCounts; hearings_this_month: number; next_hearing: NoticeNextHearing | null;
export interface NoticeNextHearing { hearing_on: ISODate; notice_id: ID; ref: string; court_name: string | null }
export interface AiSuggestion<T> { value: T | null; confidence: AiConfidence; page: number | null } // replaces
// NoticeReading.deadline: { facts: NoticeDeadlineFacts | null; confidence: AiConfidence; page: number | null };
// NoticeDetail: add  workflow: NoticeWorkflowView; legal_requests: number;
// NoticePatch, NoticeReviewSubmit: add  raised_by?: NoticeRaisedBy | null;

export interface NoticeWorkflowStep {
  id: string; name: string; kind: "system" | "task" | "approval"; notice_step: NoticeStepKey | null;
  state: NoticeStepState; who: string | null; done_at: ISODateTime | null; due_at: ISODateTime | null;
  note: string | null;
}
export interface NoticeWorkflowView {
  workflow_id: ID | null; workflow_name: string | null; steps: NoticeWorkflowStep[];
  now: { step_id: string; action: NoticeNowAction | null; can_act: boolean } | null;
}
export interface StepCompleteRequest { decision?: "done" | "approve" | "reject"; note?: string | null }

export interface AttachmentIn { filename: string; mime_type: string; content_b64: string }
export interface LegalRequestCreate { need: LegalNeed; note?: string | null; needed_by?: ISODate | null; attachments?: AttachmentIn[] }
export interface NoticeLegalRequest {
  id: ID; ref: string; subject: string | null; need: LegalNeed | null; needed_by: ISODate | null;
  status: string; stage: string; step: string | null; owner: NamedRef | null; submitted_at: ISODateTime;
}
export interface NoticeLegalRequests { items: NoticeLegalRequest[]; workflow_name: string | null; workflow_steps: string[] }

export interface AliasSuggestion { name: string; source: "rule" | "ai" | "court"; note: string | null; preselected: boolean } // replaces
export interface SearchRun { ran: boolean; reason: string | null; found: number }
export interface NoticeEntity {
  id: ID; name: string; aliases: string[]; updated_at: ISODateTime; added_by: NamedRef | null;
  possible_cases: number; last_search: { at: ISODateTime; names: number; found: number } | null;
  cost_30d_inr: number;
}
export interface NoticeEntitiesOverview {
  search: { on: boolean; schedule: string; reason: string | null };
  entities: NoticeEntity[];
}

// CourtPanel: add  our_party: string | null;
export interface PossibleCaseCounts {
  total: number; exact: number; similar: number; by_entity: { legal_entity: NamedRef | null; count: number }[];
}
export interface PossibleCasesResponse { items: CourtCandidate[]; total: number; page: number; page_size: number; counts: PossibleCaseCounts } // replaces
export interface PossibleCasesFilters { legal_entity_id?: ID; match?: "exact" | "similar" }
```

`frontend/src/lib/endpoints.ts` (T058):

```ts
// noticesApi — add
entities: () => apiFetch<NoticeEntitiesOverview>("/notices/entities"),
searchEntity: (entityId: ID) => apiFetch<SearchRun>(`/notices/entities/${entityId}/search`, { method: "POST" }),
legalRequests: (id: ID) => apiFetch<NoticeLegalRequests>(`/notices/${id}/legal-requests`),
askLegal: (id: ID, payload: LegalRequestCreate) =>
  apiFetch<NoticeLegalRequest>(`/notices/${id}/legal-requests`, { method: "POST", body: payload }),
completeStep: (id: ID, stepId: string, payload: StepCompleteRequest) =>
  apiFetch<NoticeDetail>(`/notices/${id}/steps/${stepId}/complete`, { method: "POST", body: payload }),
// courtApi — change (old callers `possibleCases(page)` keep working)
possibleCases: (page = 1, filters: PossibleCasesFilters = {}) =>
  apiFetch<PossibleCasesResponse>(`/notices/court/possible-cases${qs({ page, ...filters })}`),
```

### A2.9 Frontend pages, routes and redirects

```
/notices                      Home (page.tsx rewrite)                                  T059
  NoticesHeader (_header.tsx: title, Upload / Record buttons, NoticesNav; "Search names" button removed)
  StaleBar (unchanged)
  Waiting for you (_waiting.tsx) — ?waiting=mine|to_check|new_cases
    My cases   list tab=mine (rows: raised-by chip, subject, parties · ref, nextStep(row), due, Open/Acknowledge)
    To check   list tab=to_check (only can_see_all) — row opens /notices/{id}?tab=document&edit=1
    New cases found  <PossibleCases/> (only can_see_all): entity + exact/similar pills from counts,
                     multi-select dismiss, "Create notice" → router.push(`/notices/${created.id}`)
  Tiles: Open (open_raised "x against us · y by us") · Overdue · Due in 7 days · Hearings this month (next_hearing)
  Chart "New notices and cases per month" against us / by us (dashboard months=6; PerMonth on us/them)
  Coming up (_coming-up.tsx): reports.overdue + due_this_week + upcoming_hearings, by date, max 8; "All deadlines" → register sorted by deadline
  More numbers (<details>, closed): period / entity / raised-by filters, the other 4 dashboard charts, DashboardLists
/notices/register             All notices (label "All notices"; path kept)              T060
  attention pills · Open / Closed / All · search · team · Anyone / Against us / By us · Filters · Sort (newest / next deadline / priority)
  table: chip by raised_by (RAISED_BY_LABEL us "Filed by us", them "Filed against us")
/notices/entities             Entities (new, only can_see_all)                          T061
  left: entity cards (initials, name, N aliases · N possible cases · searched <when>), "Add another company" (resolve → create)
  right: selected entity — Edit (admins: link to /admin Parties), Search courts now (U), confirmed aliases chips (× / add → save),
         Aliases Aegis suggests (suggest; checkboxes default from preselected; badge court/rule/AI; "Dismiss the rest" clears the list, UI only; "Add N aliases" → save),
         Daily court search (search.on / schedule / reason) · Last search · Cost last 30 days · "See new cases found (N)" → /notices?waiting=new_cases&entity=<id>
/notices/[id]                 Case page (page.tsx restructure)                          T062 (+T063 components)
  Breadcrumbs All notices › ref
  _header.tsx: raised-by chip, status, priority, ref, subject, caseSentence(n); buttons Ask Legal for help (→ requests tab, form open), Draft reply, More (ActionBar)
  _case-tracker.tsx (T063): "Workflow <name> · <raised-by> · step i of n" + "Open in Workflows" (/workflow-builder/{id}, is_admin);
         steps strip (✓ done, number for now/next, skipped greyed); "Now:" sentence (nowSentence) + the one primary button for now.action (when can_act)
  tabs ?tab=document|court|activity|requests (default document)
    document: DocumentViewer (page prop) | right column: _reading-panel.tsx (view / check mode ?edit=1), DeadlinesPanel, court card, requests card, OwnershipPanel
    court:    _court-panel.tsx — sync bar + Refresh + Official portal; summary block (next hearing + purpose + days away, status/stage,
              court + level + bench, filed / CNR, parties facing each other with `our_party` marked "Us"); hearings and orders in one
              timeline (newest first, order's deadline from deadlines[court_order_id]); latest changes; "Enter a correction"; Unlink;
              when match.state is needs_confirmation: candidates with the per-detail comparison (_match-compare.ts) + Link / Leave unlinked
    activity: Timeline (unchanged)
    requests: _legal-requests-tab.tsx (T063) — form (need radio ×4, note, needed by <input type=date>, files → base64 AttachmentIn, ≤5)
              + "Sent with the request" list + "What happens next" (workflow_name / workflow_steps) + earlier requests (ref, need, status, step, owner)
```

Redirects (client `router.replace`, query kept where noted): `/notices/triage?queue=needs_review|confirm_match`
→ `/notices?waiting=to_check`; `queue=possible_cases` → `/notices?waiting=new_cases`; `/notices/[id]/review` →
`/notices/[id]?tab=document&edit=1`; `/notices/[id]/match` → `/notices/[id]?tab=court`; `/notices/reports` →
`/notices` (exists); old `/notices?tab=…` → `legacyTarget` (queues → `/notices?waiting=…`, others →
`/notices/register?…`). In-module links to `/review`, `/match`, `/notices/triage` are rewritten to the new targets.

Shared helpers in `notices/shared.ts` (T058): `RAISED_BY_LABEL: Record<NoticeRaisedBy, string>` (`us: "Filed by
us"`, `them: "Filed against us"`) and `RAISED_BY_CLASS` keyed by `raised_by` (same `us` / brand colour tokens as
today); `caseSentence(n: NoticeRow & Partial<NoticeDetail>)` — court case: `"<other side> filed this against <our
entity> in <court> · <case no>"` (them) / `"<our entity> filed this against <other side> in …"` (us); letter:
`"<other side> sent this to <our entity>"` / `"<our entity> sent this to <other side>"`; missing parts dropped;
`nowSentence(view, n)` in `_case-tracker.tsx`. `nextStep(row)` hrefs: failed checks → `?tab=document&edit=1`,
confirm match → `?tab=court`. `lib/workflow-types.ts` (T064): `NOTICE_TYPES` (two `TypeOption`s, `form:
"notice"`, `agreement_type: "them" | "us"`), `isNoticeFlow(w)`, `NOTICE_STEP_LABEL: Record<NoticeStepKey,
string>`, and `questionsFor` returning `[{field: "category", label: "Notice category", amount: false, options:
<category keys>}]` for form `notice` (option labels from `noticesApi.categories()` names). `ui.tsx` is not
touched: every primitive used (Card, Badge, Button, Tabs, LinkTabs, Modal, Select, Input, EmptyState,
MessageBar, Spinner, Breadcrumbs, LoadError, SkeletonRows) exists — confirm each export before use.

### A2.10 Deleted

Frontend: `notices/_triage-queue.tsx`; `notices/_search-names-drawer.tsx` + `.test.tsx` (Entities replaces
it); `notices/[id]/_key-facts.tsx`, `_review-form.tsx` + `.test.tsx` (→ `_reading-panel.tsx`);
`_next-step-banner.tsx` + `.test.tsx` (→ `_case-tracker.tsx`); `notices/[id]/match/_match-compare.ts` + test
(moved to `notices/[id]/`). `triage/page.tsx`, `[id]/review/page.tsx`, `[id]/match/page.tsx` become redirect
stubs. Backend: nothing deleted; `GET /notices/dashboard?direction=` is replaced by `raised_by`
(`DashboardRaised` → `RaisedCounts`); review / match / reports endpoints stay (the case page uses them).
Everything the current build does stays reachable: dashboard charts and report cards under "More numbers",
queues under "Waiting for you", Search names as Entities, review and match inside the case.

### A2.11 Path mapping and tasks (T052+)

Hotspots serialize: `backend/app/models.py` (not touched), `backend/app/jobs/tasks.py` (not touched),
`frontend/src/lib/types.ts` + `endpoints.ts` (T058 only), `frontend/src/components/ui.tsx` (not touched).
`backend/app/notices/service.py` and `routes.py`: T054 → T056 → T057 in that order.
`backend/app/workflows/service.py` and `builtin.py`: T056 → T057. Migrations: T052 → T053.

| Task | Agent | dependsOn | Wave | Files (exact) | Tests (must pass) |
|---|---|---|---|---|---|
| T052 | db-engineer | — | 1 | `backend/alembic/versions/0086_notice_simplified.py` (new), `backend/app/notices/models.py`, `backend/app/notices/court/models.py`, `backend/app/intake/models.py` | `alembic upgrade head`, `downgrade -1`, `upgrade head` on `legal_clm_test` (then `make test-db`); `ruff check .`; existing notice + intake suites green |
| T058 | frontend-dev | — | 1 | `frontend/src/lib/types.ts`, `frontend/src/lib/endpoints.ts`, `notices/shared.ts` + `shared.test.ts`, `notices/_links.ts` + `_links.test.ts`, `notices/_nav.tsx` + `_nav.test.tsx` (Home / All notices / Entities), `notices/_header.tsx`, `notices/triage/page.tsx` + `triage/page.test.tsx` (redirect), `notices/[id]/review/page.tsx` (redirect), `notices/[id]/match/page.tsx` (redirect); plus the minimal compile fixes the type changes force anywhere under `frontend/src/app/(app)/notices/` (one-liners such as `direction` → `raised_by` in `page.tsx`, `_dashboard-charts.tsx`, `_filters.tsx`, `_notice-table.tsx`, `[id]/_header.tsx`, and test fixtures that now need `raised_by*`, `workflow`, `legal_requests`, `our_party`, `counts`, `preselected`, `page`) — nothing more; each file's rework belongs to its later task | vitest: RAISED_BY_* by raised_by, `caseSentence` (4 shapes + missing parts), `legacyTarget` new targets, nav tabs per viewer, triage redirect; `npm run typecheck` |
| T054 | backend-dev | T052 | 2 | `backend/app/notices/schemas.py` (all of A2.7's notices part, complete), `backend/app/notices/raised_by.py` (new), `backend/app/notices/service.py` (row/detail fields incl. empty `workflow` + `legal_requests` count, page refs in `_reading_view`, filters `mine` / `to_check` / `raised_by` / `sort`, summary fields, review + patch `raised_by`), `backend/app/notices/reports.py` (dashboard us/them), `backend/app/notices/routes.py` (dashboard `raised_by`), `backend/app/notices/registration.py`, `backend/app/notices/checks.py`, `backend/app/notices/reading.py` (store `page_map`); tests `backend/tests/test_notice_raised_by.py` (new), `backend/tests/test_notice_page_refs.py` (new), edit `test_notice_search_reports.py` (dashboard shape) | `decide` table (petitioner/complainant/appellant/applicant → us; respondent/accused → them; mixed/none → direction); person choice survives re-read + settle; `null` hands back; court-linked refresh flips + history row; list `raised_by` filter, `mine`, `to_check` (403 without R), `sort=deadline` order; summary `open_raised` / `hearings_this_month` / `next_hearing`; dashboard us/them; page found / not found / no page_map; `ruff`, affected suites |
| T059 | frontend-dev | T058 | 2 | `notices/page.tsx`, `notices/_waiting.tsx` (new) + `_waiting.test.tsx`, `notices/_coming-up.tsx` (new), `notices/_possible-cases.tsx` + test, `notices/_dashboard-charts.tsx` + test, `notices/page-stale.test.tsx`; delete `notices/_triage-queue.tsx` | waiting tabs hidden without `can_see_all`; `?waiting=` selects tab; `?entity=` preselects the entity pill; possible-cases pills from `counts`, Create navigates to the case; chart us/them; "More numbers" closed by default; typecheck |
| T060 | frontend-dev | T058 | 2 | `notices/register/page.tsx`, `notices/_filters.tsx` + test, `notices/_notice-table.tsx` + test, `notices/_attention-strip.tsx` + test | raised-by filter sends `raised_by`; sort sends `sort`; chip by `raised_by`; needs-review link → `/notices?waiting=to_check`; typecheck |
| T061 | frontend-dev | T058 | 2 | `notices/entities/page.tsx` (new), `notices/entities/_entity-list.tsx` (new), `notices/entities/_entity-detail.tsx` (new), `notices/entities/page.test.tsx` (new); delete `notices/_search-names-drawer.tsx` + `.test.tsx` | add entity (resolve → create), alias add/remove → save, suggestions preselected + "Add N aliases", Search courts now result line, search off reason, non-`can_see_all` redirect to `/notices`; typecheck |
| T063 | frontend-dev | T058 | 2 | `notices/[id]/_case-tracker.tsx` (new) + `_case-tracker.test.tsx`, `notices/[id]/_legal-requests-tab.tsx` (new) + `_legal-requests-tab.test.tsx` | tracker states + "Now:" sentence per action + button only when `can_act`; empty state with "Add starter workflows" only for admins; approve/reject (reject needs note) call `completeStep`; Ask Legal form validation (other needs note, ≤5 files), base64 files, list rows; typecheck |
| T064 | frontend-dev | T058 | 2 | `frontend/src/lib/workflow-types.ts` + `workflow-types.test.ts` (new), `workflow-builder/page.tsx`, `workflow-builder/[id]/_designer.tsx`, `intake/_request-overview.tsx` + `_request-overview.test.tsx` | notice types grouped as "Notices"; notice workflow palette = System step (with "Completes when" select of `NOTICE_STEP_LABEL`), Task, Approval; no parallel / only-when for notice workflows; category condition; request picker hides notice workflows; typecheck |
| T055 | backend-dev | T054 | 3 | `backend/app/notices/court/schemas.py`, `backend/app/notices/court/service.py`, `backend/app/notices/court/routes.py` (rows 64–66 + params), `backend/app/notices/court/provider_calls.py`, `backend/app/notices/court/discovery.py`, `backend/app/notices/entities.py` (new), `backend/app/notices/search_names.py`; tests `backend/tests/test_notice_entities.py` (new), edit `test_court_discovery.py`, `test_notice_search_names.py`, `test_court_panel_refresh.py` | overview counts / last search / 30-day cost per entity; search-now 403 without U, 404 other org, gate off → `ran=false`; ledger carries `legal_entity_id`; possible-cases filters + unfiltered counts; court suggestions + `preselected`; `our_party`; link/unlink refresh raised_by |
| T056 | backend-dev | T054 | 3 | `backend/app/notices/legal_requests.py` (new), `backend/app/notices/service.py` (`_file_request` kwargs + `notice_id`), `backend/app/notices/routes.py` (rows 69–70), `backend/app/intake/agents.py`, `backend/app/intake/triage_agent.py`, `backend/app/workflows/service.py` (`_used_for_rank` exception, `pinned_flow_for_type`), `backend/app/workflows/builtin.py` ("Litigation Support"); tests `backend/tests/test_notice_legal_requests.py` (new), edit `test_notice_actions.py` (escalate / move set `notice_id`) | request filed with type, `notice_id`, field_values, carried-over description, notice documents + user files attached; notice status unchanged; history + audit; 404 / 403 / 409 / 422; list + step + workflow preview; litigation-classified request still auto-starts "Litigation Support" (mock); other type pins still yield to litigation (existing tests); `test_contract_workflow_library.py` green |
| T062 | frontend-dev | T058, T063 | 3 | `notices/[id]/page.tsx`, `notices/[id]/_header.tsx` + `_header.test.tsx`, `notices/[id]/_reading-panel.tsx` (new) + `_reading-panel.test.tsx`, `notices/[id]/_document-tab.tsx`, `notices/[id]/_document-viewer.tsx`, `notices/[id]/_court-panel.tsx` + `_court-panel.test.tsx`, `notices/[id]/_match-compare.ts` + `_match-compare.test.ts` (moved), `notices/[id]/_action-bar.tsx` + test; delete `_key-facts.tsx`, `_review-form.tsx` + test, `_next-step-banner.tsx` + test, `match/_match-compare.ts` + test | check mode marks failed-check fields, raised-by switch sends `raised_by`, confirm sends `confirm: true`, add-as-alias offer only for U; page link opens viewer at that page; court summary marks `our_party`; hearings+orders merged; candidates compare inside the tab; `?tab` / `?edit` honoured; typecheck |
| T053 | db-engineer | T052 · **Q2** | 3 | `backend/alembic/versions/0087_notice_workflow_pin.py` (new), `backend/app/notices/models.py` | upgrade / downgrade / upgrade on `legal_clm_test`; `ruff` |
| T057 | backend-dev | T053, T054, T056 · **Q2** | 4 | `backend/app/notices/workflow.py` (new), `backend/app/notices/service.py` (detail `workflow`, attach on category change), `backend/app/notices/routes.py` (row 71), `backend/app/notices/raised_by.py` (call `attach`), `backend/app/workflows/service.py` (A2.3 builder rules, `select_notice_flow`, `start_flow` guard), `backend/app/workflows/builtin.py` (two notice starters), `backend/app/intake/flow_agent.py` (`flow_catalog` skip); tests `backend/tests/test_notice_workflow.py` (new) | builder accepts / refuses notice criteria and steps; selection by raised_by + category; every step key's done / skipped rule; complete task; approve; reject returns the earlier task; 403 / 409 / 422; who may approve (lead / member / fallback U); pin changes only before the first completed step; approver notified once; `start_flow` 422; catalog skip; seed idempotent; `test_contract_workflow_library.py` + flows suites green |
| T065 | qa-engineer | all | 5 | `specs/018-legal-notice-court-sync/verification.md` (A2 section) | D1–D7 walk-through in the browser on the dev stack with `MOCK_CLAUDE=true`; redirects; CI trio |

### A2.12 Decisions

- **Path `/notices/register` kept** (label "All notices"): every existing link keeps working; renaming the
  path buys nothing. Rejected: `/notices/all` + another redirect.
- **raised_by stored, not computed on read**: the list, summary and dashboard filter and count on it in
  SQL. Rejected: derive per row on read (cannot filter or count without loading every notice).
- **Ask Legal = request type "Litigation Support" + a pinned workflow**, reusing triage, owner assignment
  and auto-start. Rejected: notices code starting a workflow by id (a second way to pick workflows).
- **`intake_request.notice_id` column** rather than a `field_values` key: indexed, FK-checked, and the
  migration folds the old single link (`notice.intake_request_id`) into it. `notice.intake_request_id`
  stays for escalate's "already linked" rule.
- **Page refs found by code** (the value's words located in the PDF text through the extractor's
  `page_map`), no AI change. Dates and values not written verbatim show no page. Rejected: asking the model
  for pages (prompt and schema change, and a model's page number is a claim nobody checked). No in-PDF
  highlighting (the viewer is the browser's PDF viewer).
- **The tracker is a read model** (`NoticeWorkflowView` on `NoticeDetail`): every action already returns
  `NoticeDetail`, so the tracker moves with each click and no new fetch is needed.

### A2.13 Risks

- Q2 unanswered blocks only T053 / T057; the page then shows the tracker's empty state.
- Existing court-linked notices keep the direction-based `raised_by` until the backfill command runs or
  the next check (A2.2).
- Adding "Litigation Support" to `BUILTIN_EXTRA_TYPES` shows it wherever those types are offered (the
  general form's type list, the builder's request-type pins) — intended.
- The `_used_for_rank` / triage exception is two one-line conditions in shared intake code; the existing
  litigation-yield tests must stay green.
- `create_request` runs AI triage inline for the Ask Legal request (same as escalate today): one model call
  per request; tests run with mocks on.
- After deploy an admin presses "Seed defaults" (or the tracker's "Add starter workflows") once; nothing
  seeds automatically (same as the contract library).

### A2.14 As built (2026-12-01)
All of T052–T064 built (status/board.md). Migrations 0086 + 0087 applied to dev (single head `0087_notice_workflow_pin`); `python -m app.notices.raised_by --backfill` run on dev (6 notices re-decided from the court record).
- Module: Home (`/notices`, Waiting for you: My cases / To check / New cases found; tiles; monthly chart against us / by us; Coming up; "More numbers" collapsed) · All notices (`/notices/register`, sort added) · Entities (`/notices/entities`, aliases + AI suggestions incl. names seen in court records, search courts now, daily search status, 30-day cost). Triage / review / match / reports redirect.
- Case page: header with Filed by us / Filed against us + one sentence, `CaseTracker` (option C, steps pinned from the notice workflow, `POST /notices/{id}/steps/{step_id}/complete`), tabs Notice document (viewer beside "What Aegis read", page refs, check mode `?edit=1` with the who-raised-it switch) · Court record (summary block, parties with our side marked, hearings + orders timeline, match candidates inside) · Activity · Legal requests (Ask Legal form inline → Litigation Support intake request linked by `intake_request.notice_id`).
- Workflows builder edits notice workflows (`notice::them` / `notice::us`, System step / Task / Approval, category condition); starters "Notice — filed against us/by us" and "Litigation Support" come from Seed defaults or the tracker's "Add starter workflows" — **not yet seeded on dev** (left for an admin, since seeding also restores any deleted built-in workflows).
- Known limits: "last search" per entity is inferred from ledger calls (only calls after 0086 carry the entity); "Confirm and send to team" is not disabled client-side while checks fail (the server decides); notice workflow steps still sit in the builder's stage lanes; a Litigation Support answer's files are not copied back to the notice.
- Checks: frontend typecheck clean, 2251 vitest pass; 1049 notice/court/intake/workflow/flow/parties/menu pytest pass; ruff clean; screens checked in the browser.

### A2.15 Court orders as documents (2026-12-01, T066–T067)
Built directly at the user's request ("why is the original document not shown"): notices from the court search have no paper notice and baseline orders were never downloaded. Live-verified (one real call): `GET case/{cnr}/order-md/{filename}` returns `pdfBase64` + `markdownContent` (the old `case/{cnr}/order/{filename}` returns metadata only). Provider `order_document()` replaces `order_text()`; price ₹1.75 base / ₹5.25 PAYG (ledger purpose `order_document`); migration `0088_court_order_file` adds `court_case_order.storage_object_id` (applied to dev). `POST /notices/{id}/court/orders/{order_id}/document` downloads once (gate, blocks, spend and rate limits as refresh), stores the PDF + text and queues the AI reading (baseline orders included, since a person chose to pay); `GET …/document/content` streams the PDF. Case page: the Notice document tab lists "From the court record" orders under "Attach the notice when it arrives" (a paper document stays primary); opening one not yet downloaded asks first with the price; the Court record tab's "Open order" uses the same flow. Checks: 2256 vitest, 469 notice/court pytest, ruff clean; checked in the browser up to the confirm (no download made).

## Addendum A3 — Notices v3: entity → discovery → scored identification → one case file with an automatic workflow

Addendum status: **APPROVED** (user, 2026-12-01: "build v3"). Inputs: `docs/notice-redesign-v3/brief.md`,
`decisions.md` (D1–D8 + defaults, final), `audit.md` (file:line facts), `ecourts-capabilities.md` (provider facts);
approved design `notices-design/project/V3{Entities,Discovery,Review,Cases,Workflows,CaseFile}.dc.html` +
`notices.css` (frontend agents read these for layout and copy). Navigation = five numbered steps
**1 Entities › 2 Case discovery › 3 Human review › 4 Confirmed cases › 5 Active workflows**; `/notices` lands on
Active workflows, or Entities when no entity is monitored yet. No Home, no charts (D8).

### A3.0 What changes, in one screen

| Decision | Designed as | Tasks |
|---|---|---|
| D1 one case file per court case | Partial unique index `uq_notice_org_court_case` on `notice(org_id, court_case_id)`. Every path that would make a second row attaches instead: confirmation reuses the case file; a paper notice whose court match finds a case that already has a case file is **merged into it** (documents + deadlines move, paper-only dates copied, the paper row soft-deleted with `merged_into_id`) | T068, T074, T075 |
| D2 rules score, AI explains the middle | `court_case_candidate` becomes the one identification table: `score` 0–1, `identification` identified / needs_review / unlikely, `evidence[]`, `uncertainties[]`, `missing[]`, `matched_aliases[]`, `our_role`, AI `ai_leaning` + `ai_explanation` (needs_review only), `decided_by` auto/person + `decision_reason`. Thresholds in `AdminSetting notices.identification` (default 0.85 / 0.50), edited in Admin → Court data with a validation table over person-labelled cases | T068, T072, T075, T083 |
| D3 all years | A person's search pages through **every** result per confirmed name (`pageSize` 200, no filing-date floor), merging duplicates by CNR and recording every name that hit. The 07:00 IST daily run keeps the 30-day floor and only covers entities someone has searched (A3.12 decision) | T071, T073 |
| D4 no hard cap | Every page goes through `CourtCalls` (ledger, rate caps, budget alerts as today). Confirming names shows the estimate first | T071, T073, T077 |
| D5 decided case = history | A confirmed case that the court has decided becomes a closed case file (`closure_reason='decided'`): no case-detail call, no routing, no workflow pin, no monitoring | T074, T076 |
| D6 AI category | `case_category_agent` picks a category from the search record before the case file is made; routing rules + `select_notice_flow` do the rest; a person changes it in the check step | T070, T072, T074 |
| D7 clear dev data | `python -m app.notices.court.reset_dev` (dry run by default, `--apply` deletes). Run by the orchestrator after `0089` is applied, never by an agent | T084 |
| D8 no charts | `GET /notices/dashboard`, `GET /notices/reports`, `reports.py` and the Home page are deleted | T069, T076 |
| Defaults | Aliases are edited only on Entities (Admin → Parties links there; the case page's "add as alias" offer goes). "Confirm names and search courts" shows searches × price first. Landing = Active workflows | T069, T073, T077, T082, T083 |
| Brief §4/§5 | Confirmation automatically creates the case file, fetches the case detail **once**, sets the AI category, routes, pins the notice workflow (option C). The case page shows the workflow, a **Now** panel (who, what is needed, what is pending, **blocked + why**), a **Key dates** table with a source per date, and A · Original notice / B · Court case / C · Case documents kept apart | T074, T076, T082 |
| Brief §7 dates | 7 named dates, never substituted: `notice.notice_date`, `notice.received_on` (paper or a person only, **NULL = "Unavailable" for a court-found case**; `received_on = today` on accept is deleted), `court_case.filing_date`, `court_case.last_hearing_date`, `court_case.next_hearing_date`, `notice_document.document_date` / `court_case_order.order_date`, `court_case.last_success_at` / `court_case_order.retrieved_at` / candidate `retrieved_at` | T068, T074, T076 |
| Retired | `accept_possible_case` ("Create notice"), possible-cases endpoints + UI, Home + `_waiting` / `_coming-up` / charts / register table, the three queues (now: Human review = found cases needing review + paper notices whose court match needs confirming; failed reading checks are the case's own **Check details** workflow step), the Admin → Parties alias editor, the immediate paid search on alias save | T069, T073, T075, T076, T083 |

### A3.1 Architecture (how the pieces fit)

```
Entities (names confirmed)          POST /notices/entities/{id}/search  ──►  JobRun court_discovery (Celery, _run_ai_job chain)
                                     daily beat 01:30 UTC (30-day floor) ─┘        │ per name: page 1..n (CourtCalls.search_page, ledger row per page)
                                                                                   │ merge by CNR, union matched_aliases, keep search fields
                                                                                   │ identify.score() (rules, no AI)  → candidate upsert, commit per page
                                                                                   ▼
                                       candidate.identification ──► identified ──► JobRun court_identification ─► identification.confirm(auto)
                                                                    needs_review ─► JobRun court_identification ─► identify.explain (AI writes why)
                                                                    unlikely ─────► stays pending (Case discovery list only)
Human review ── POST /notices/discovery/{id}/confirm ─► identify.pick_category_sync ─► identification.confirm(person)
             └─ POST /notices/discovery/{id}/reject  ─► status rejected (uq index: never inserted again)

identification.confirm:  decided in court? ─yes─► case file closed 'decided' (court_case built from the search row, stopped)  [D5]
                                            └no──► get_case ONCE ─► court_case row (baseline orders) ─► Notice (uq per case)
                                                   ─► category (AI) ─► settle_review ─► raised_by.refresh ─► workflow.attach (pin)
                                                   ─► route_notice (team + owner) ; no 'link' sync run (double fetch removed)
paper notice upload ─► reading ─► court matching ─► case already has a case file? ─► case_files.attach_paper (merge)
```

Convention templates: the job pattern is `reading.queue_reading` / `run_reading_job` (own job marking, commit before
dispatch); the AI agents copy `notice_order_deadline_agent` (standalone agent: catalog + features + prompt + schema +
mock); settings in `AdminSetting` copy `court/spend.py` (`get_settings` / `save_settings`); list endpoints copy
`NoticesService.list_notices` (visible_filter, page/page_size).

### A3.2 Data model — one migration `0089_notice_case_files` (22 chars; down_revision `0088_court_order_file`)

`docker compose exec backend alembic heads` → `0088_court_order_file (head)` on 2026-12-01. One migration only, so
no two migration tasks can run in parallel. No new table, so `backend/app/models.py` is not touched.

| Table | Column / object | Type | Constraint / index | Data step |
|---|---|---|---|---|
| `court_case_candidate` | `score` | `NUMERIC(3,2) NULL` | `ck_court_case_candidate_score`: `score IS NULL OR score BETWEEN 0 AND 1` | — (NULL on match candidates and old rows) |
| | `identification` | `VARCHAR(12) NULL` | `ck_…_identification`: NULL or IN (`identified`,`needs_review`,`unlikely`) | — |
| | `evidence` | `JSON NOT NULL DEFAULT '[]'` | `[{signal, detail, weight}]` | — |
| | `uncertainties` | `JSON NOT NULL DEFAULT '[]'` | `[str]` | — |
| | `missing` | `JSON NOT NULL DEFAULT '[]'` | `[str]` | — |
| | `matched_aliases` | `JSON NOT NULL DEFAULT '[]'` | every confirmed name whose search returned the CNR | `= json_build_array(matched_name)` where `matched_name` is not null |
| | `our_role` | `VARCHAR(40) NULL` | lower-cased role of `matched_party` in the record | — |
| | `case_status` | `VARCHAR(200) NULL` | the search row's `caseStatus` | — |
| | `registration_date` | `DATE NULL` | search row | — |
| | `next_hearing_date` | `DATE NULL` | search row | — |
| | `decision_date` | `DATE NULL` | search row | — |
| | `retrieved_at` | `TIMESTAMPTZ NOT NULL` | when the search row was last fetched | `= created_at`, then `SET NOT NULL` |
| | `ai_leaning` | `VARCHAR(10) NULL` | NULL or IN (`ours`,`not_ours`,`unsure`) | — |
| | `ai_explanation` | `TEXT NULL` | — | — |
| | `ai_call_id` | `VARCHAR(36) NULL` | the gateway ledger call id (no FK) | — |
| | `decided_by` | `VARCHAR(6) NULL` | NULL or IN (`auto`,`person`) | `'person'` where `decided_by_user_id` is not null |
| | `decision_reason` | `VARCHAR(500) NULL` | — | — |
| | `status` values | — | `ck_court_case_candidate_status` replaced: IN (`pending`,`linked`,`confirmed`,`rejected`,`superseded`) | `accepted → confirmed`, `dismissed → rejected` **before** the constraint swap |
| | index | — | `ix_court_case_candidate_org_entity_status (org_id, legal_entity_id, status)` | — |
| `notice` | unique index | — | `uq_notice_org_court_case (org_id, court_case_id) UNIQUE WHERE court_case_id IS NOT NULL AND deleted_at IS NULL` | **pre-check**: `SELECT org_id, court_case_id … GROUP BY … HAVING count(*) > 1`; any row → `RuntimeError("Two live notices share a court case: <ids>. Merge or close one, then upgrade.")` (dev has none, audit §4) |
| | `merged_into_id` | `VARCHAR(36) NULL` | FK `fk_notice_merged_into_id` → `notice.id ON DELETE SET NULL`; `ix_notice_merged_into_id` | — |
| | `closure_reason` values | — | `ck_notice_closure_reason`: + `decided` | — |
| | `court_match_method` values | — | `ck_notice_court_match_method`: + `auto_identified` | — |
| | received date fix | — | — | `UPDATE notice SET received_on = NULL WHERE source = 'discovery' AND received_via IS NULL AND NOT EXISTS (SELECT 1 FROM notice_document d WHERE d.notice_id = notice.id)` (the "received today" the old accept wrote) |
| `notice_document` | `document_date` | `DATE NULL` | — | — |
| | `document_date_source` | `VARCHAR(10) NULL` | `ck_notice_document_document_date_source`: NULL or IN (`reading`,`person`) | — |
| `court_case_order` | `retrieved_at` | `TIMESTAMPTZ NULL` | when the order's PDF/text was downloaded | — (old rows: unknown, shown "Unavailable") |

Downgrade, in reverse: drop `retrieved_at`, `document_date_source` (+ check), `document_date`; map
`court_match_method 'auto_identified' → 'confirmed_by_person'`, `closure_reason 'decided' → 'closed'`, restore both
checks; drop `merged_into_id` (FK, index), `uq_notice_org_court_case`; map `confirmed → accepted`,
`rejected → dismissed`, restore the old status check; drop the candidate index and columns. The `received_on` data fix
is not reversed (the value was invented; say so in the docstring).

Model constants (T068): `court/models.py` — `CANDIDATE_STATUSES = ("pending", "linked", "confirmed", "rejected",
"superseded")`, `IDENTIFICATIONS = ("identified", "needs_review", "unlikely")`, `AI_LEANINGS = ("ours", "not_ours",
"unsure")`, `DECIDED_BY = ("auto", "person")`; `notices/models.py` — `CLOSURE_REASONS += ("decided",)`,
`COURT_MATCH_METHODS += ("auto_identified",)`, `DOCUMENT_DATE_SOURCES = ("reading", "person")`; the unique index and
`merged_into_id` declared in `Notice.__table_args__` / columns so `create_all` (exam DB) matches. `similar_name` stays
(match candidates still use it). Org scoping: every new column is on an org-scoped table; every query below filters
`org_id`.

**Settings:** none. Thresholds live in `AdminSetting` key `notices.identification` = `{"auto_min": 0.85,
"review_min": 0.50}` (absent = defaults). No new `MOCK_*` flag: the eCourts client already sits behind
`MOCK_ECOURTS` / `COURT_SYNC_ENABLED`, the AI behind `MOCK_CLAUDE`, so `validate_runtime_settings()` and
`test_phase10_security_hardening.py` are unchanged.

### A3.3 Provider layer (T071) — `integrations/ecourts.py`, `_ecourts_mock.py`, `court/provider_calls.py`, `court/policy.py`

```python
class ProviderCaseSummary(BaseModel):          # + four search-row fields (free with the search call)
    case_status: str | None = None             # caseStatus
    registration_date: Day = None              # registrationDate
    next_hearing_date: Day = None              # nextHearingDate
    decision_date: Day = None                  # decisionDate
# _summary_fields adds them; _parse_case must then STOP passing next_hearing_date / decision_date as separate
# kwargs (they now come from _summary_fields: a duplicate keyword is a TypeError). ProviderCase keeps `status`.

class SearchPage(BaseModel):
    hits: list[ProviderCaseSummary]
    total_hits: int | None                     # totalHits
    page: int
    total_pages: int | None                    # totalPages
    has_next: bool                             # hasNextPage; else page < totalPages; else len(hits) == page_size

class CourtProvider(Protocol):                 # + 
    def search_page(self, query: SearchQuery, page: int) -> SearchPage: ...
# EcourtsIndiaProvider.search(query) == search_page(query, 1).hits  (matching.py callers unchanged)
# CourtCalls.search_page(query, page) -> SearchPage   (endpoint "search", one ledger row per page, billed per page)
```

Live params: `pageSize`, `litigants`, `nameMatchMode` (verified); `page=<n>` (**live-key:** the vendor documents
`page` / `totalPages` / `hasNextPage` in the response, the request name is assumed); `sortBy="filingDate desc"`
replaces `sortOrder` (**live-key:** the docs' example shows `sortBy`; our old `sortOrder` may have been ignored);
`filingDateFrom` only for the daily run (seen in the docs' examples); `filingDateTo` is not sent by discovery
(unconfirmed). **live-key:** that v2 search rows really carry `caseStatus` / `registrationDate` / `nextHearingDate` /
`decisionDate` (docs say so; one probe did not check) — a missing field parses as None and shows "Unavailable", never
a guess. Mock: `search_page` pages deterministically over its fixtures (`hits[(page-1)*size : page*size]`,
`total_hits`, `has_next`); fixtures gain `case_status` ("Pending"; one `"DISPOSED"` with `decision_date
2021-08-12`) so decided cases are testable.

`policy.py` adds: `DISCOVERY_PAGE_SIZE = 200`, `DISCOVERY_PAGE_SAFETY = 500` (pages per name; only a runaway loop
reaches it), `PAGES_PER_NAME_GUESS = 2`, `DEFAULT_THRESHOLDS = {"auto_min": 0.85, "review_min": 0.50}`;
`DISCOVERY_LOOKBACK_DAYS = 30` stays (daily run).

### A3.4 Identification rules (T072) — `app/notices/court/identify.py` (new, pure where possible)

`core(x)` = `checks.normalize_entity_name(x)` with leading tokens `m s` / `messrs` / `the` removed. A name is
**short** when its core has one word or fewer than 6 characters (the same rule as `AliasSuggestion.preselected`).
Our names = entity name + confirmed aliases.

**Base — the best party match in the record (highest weight wins):**

| signal | when | weight | written as |
|---|---|---|---|
| `legal_name` | `core(party) == core(entity.name)` | 0.90 | evidence "`<Role>` is named “`<party>`”, our registered name." |
| `exact_name` | `core(party) == core(alias)` | 0.85 | evidence "`<Role>` is named “`<party>`”, one of the confirmed names." |
| `name_with_extra_words` | a not-short confirmed core appears as whole consecutive words inside `core(party)` with other words | 0.65 | evidence "… contains the confirmed name “`<n>`”." + uncertainty "The name adds “`<extra words>`”, so it could be a different party with a similar name." |
| `similar_name_only` | the first word of a confirmed core appears in `core(party)` (includes extra-word matches on a short name) | 0.30 | uncertainty "“`<party>`” is not one of the confirmed names." |
| `no_party_match` | nothing above | 0.10 | uncertainty "No party carries a confirmed name; the court search matched other text." |

**Modifiers:**

| signal | when | weight | written as |
|---|---|---|---|
| `short_alias` | best is `exact_name` on a short name | −0.15 | uncertainty "Matched only on the short name “`<n>`”, which other parties also use." |
| `several_names` | ≥ 2 distinct `matched_aliases` (by core) | +0.05 | evidence "Found by `<k>` of the confirmed names." |
| `confirmed_before` | core(matched party) equals the matched party of a case a **person** confirmed for this entity | +0.10 | evidence "A person confirmed another case naming “`<party>`” as ours." |
| `rejected_before` | … a case a person **rejected** for this entity | −0.35 | uncertainty "A person said a case naming “`<party>`” was not ours on `<date>`." |
| `usual_case_type` | the entity has ≥ 5 confirmed cases (any decider) and ≥ 30 % share this `case_type` (case-insensitive) | +0.05 | evidence "A `<case type>` case, the kind this entity usually faces (`<k>` of its `<n>` cases)." |

`score = round(clamp(sum, 0, 1), 2)`; `identification` = `identified` if `score ≥ auto_min`, `needs_review` if
`score ≥ review_min`, else `unlikely` (both bounds inclusive). `our_role` = the matched party's role, lower-cased.
`missing` (no weight): "The court record has no filing date." (no `filing_date`) · "No next hearing date is listed
yet." (no `next_hearing_date` and not decided) · "No case number yet (the case may not be registered)." · "The record
does not say which side we are on." (matched party has no role). Self-reinforcement guard: auto confirmations never
feed `confirmed_before` / `rejected_before` (person labels only).

Frozen interface:

```python
THRESHOLDS_KEY = "notices.identification"

@dataclass(frozen=True)
class Thresholds:
    auto_min: float
    review_min: float

@dataclass(frozen=True)
class EntityHistory:
    confirmed_types: dict[str, int]        # lower-cased case_type -> count, confirmed candidates (any decider)
    confirmed_total: int
    person_confirmed_parties: frozenset[str]   # core(matched_party)
    person_rejected_parties: dict[str, date]   # core(matched_party) -> decided_at date

@dataclass(frozen=True)
class Scored:
    score: float
    identification: str                    # identified | needs_review | unlikely
    matched_party: str | None
    our_role: str | None
    evidence: list[dict]                   # [{"signal", "detail", "weight"}]
    uncertainties: list[str]
    missing: list[str]

def get_thresholds(db, org_id: str) -> Thresholds                          # defaults when unset
def save_thresholds(db, org_id: str, t: Thresholds) -> None               # no commit, no audit (caller audits)
def band(score: float, t: Thresholds) -> str
def entity_history(db, org_id: str, legal_entity_id: str) -> EntityHistory
def score(*, legal_name: str, aliases: list[str], matched_aliases: list[str], parties: list[dict],
          case_type: str | None, case_number: str | None, filing_date: date | None,
          next_hearing_date: date | None, decided: bool, history: EntityHistory, thresholds: Thresholds) -> Scored
def case_title(parties: list[dict]) -> str        # "<first petitioner>[ and others] v. <first respondent>[ and others]"; "" -> "Untitled case"
def is_decided(case_status: str | None, decision_date: date | None) -> bool   # decision_date set or status upper in {"DISPOSED","DECIDED"} (live-key: other status words)
def validation(db, org_id: str, t: Thresholds) -> dict
    # {"labelled": int, "bands": [{"band", "ours", "not_ours"} x3 in order identified/needs_review/unlikely],
    #  "wrong_auto": int, "missed": int, "note": str | None}; labelled = discovery candidates with decided_by='person'
    #  and status confirmed (ours) / rejected (not ours), banded by their stored score under `t`;
    #  wrong_auto = rejected with score >= auto_min; missed = confirmed with score < review_min;
    #  note = "Fewer than 20 cases have been labelled by a person, so treat these numbers as a rough guide." when < 20
async def explain(db, cand: CourtCaseCandidate, *, job_id: str) -> None
    # case_identification_agent; writes ai_leaning, ai_explanation, ai_call_id; no commit; raises on AI failure
def pick_category_sync(db, cand: CourtCaseCandidate, *, user_id: str | None) -> tuple[str | None, str | None, str | None]
async def pick_category(db, cand: CourtCaseCandidate, *, job_id: str) -> tuple[str | None, str | None, str | None]
    # case_category_agent -> (category_id or None, reason or plain failure sentence, call_id or None); NEVER raises:
    # a key that is not an active category of the org, or any AI failure, gives category None
```

### A3.5 AI agents (T070) — standalone agents through the gateway

| id | tool | max_tokens / temp | input (user prompt) | output model (`app/ai/schemas.py`) | mock payload (`_claude_mock.py`) |
|---|---|---|---|---|---|
| `case_identification_agent` | `explain_case_identification` | 500 / 0.0 | entity name, confirmed names, parties with roles, court, case type, status, filing date, the rule evidence + uncertainties + missing, score and band | `CaseIdentificationOutput {leaning: Literal["ours","not_ours","unsure"], explanation: str = Field(max_length=600)}` | `{"leaning": "unsure", "explanation": "Mock mode: no explanation."}` |
| `case_category_agent` | `pick_case_category` | 300 / 0.0 | the org's active categories (key, name, description), case type, court name + level, our role, the other side's names, status | `CaseCategoryOutput {category_key: str \| None = None, reason: str = Field("", max_length=300)}` | `{"category_key": null, "reason": "Mock mode"}` |
| `entity_alias_agent` (changed) | unchanged | unchanged | unchanged | `EntityAlias` + `kind: Literal["abbreviation","short_form","spelling","former_name"] = "spelling"` | add `"kind"` to both mock aliases |

Prompt rules (`prompt_versions.py`, banners like the other notice agents; versions are content hashes, so editing the
alias prompt re-versions it): identification — "Explain from the facts given only; never invent an address, a
director or a relationship; say what would settle it; you do not decide, a person does". Category — "Pick exactly one
key from the list or null; never invent a key". Alias — also list **former names** of the same company, and give each
suggestion a `kind`. Registered in `agent_catalog.STANDALONE_AGENTS` (module `app.notices.court.identify`, functions
`explain` / `pick_category`), `gateway/features.py` (`_FEATURE_LABELS` "Court case identification" / "Court case
category", "Analysis & extraction"; `_AGENT_CALL_SHAPE`; `_AGENT_OUTPUT_MODELS`). Context
`AICallContext(org_id, user_id, resource=("court_case_candidate", cand.id), job_id)`.

### A3.6 Discovery job (T073) — `app/notices/court/discovery.py` (rewrite), `app/jobs/tasks.py`

A run is a `JobRun` (`job_type="court_discovery"`, `resource_type="legal_entity"`, `resource_id=entity.id`,
`idempotency_key=f"court_discovery:{entity_id}:{attempt}"` where attempt = count of that entity's earlier runs, as
`queue_reading` does). Progress and results live in `job_run.metadata_json` (frozen keys):
`{"all_years": bool, "names": [{"name", "pages", "results", "state": "pending|done|failed|stopped", "note"}],
"searches": int, "results": int, "distinct": int, "new_cases": int, "already_on_file": int, "identified": int,
"needs_review": int, "unlikely": int, "cost_inr": float}`; `job_run.progress` = names done / names × 95.

```python
def start(db, org_id: str, entity_id: str, *, actor_user_id: str | None, all_years: bool) -> tuple[JobRun, bool]
    # (run, created). A queued/running run of that entity is returned as is (created False). Writes audit
    # court_discovery.started (resource legal_entity, metadata {job_id, all_years, names}), commits, dispatches, commits.
def run_discovery_job(db, job: JobRun) -> None       # sync; marks its own job SUCCEEDED / FAILED; never raises a provider error
def run_view(job: JobRun) -> s.DiscoveryRun          # metadata -> schema (used by entities.py and T075)
def latest_run(db, org_id: str, entity_id: str) -> JobRun | None
def monitored_entity_ids(db, org_id: str) -> set[str] # entities with at least one court_discovery run
def run_all(db, *, today: date) -> dict               # beat: start(all_years=False) for every monitored active entity; no tick lock
```

The run, per confirmed name (entity name + aliases, de-duplicated by core):

1. `page = 1..`: `CourtCalls(db, org, purpose="discovery", legal_entity_id=entity.id).search_page(SearchQuery(
   litigants=[name], name_match_mode="phrase", newest_first=True, filed_from=None if all_years else today-30d,
   page_size=DISCOVERY_PAGE_SIZE), page)`.
2. **Loop guard:** from page 2, a page that brings no CNR not already seen for this name stops the name with note
   "The provider sent the same results again, so paging stopped." (protects spend if the `page` parameter is wrong);
   `DISCOVERY_PAGE_SAFETY` stops it with "Stopped after 500 pages for this name."
3. Each hit: CNR with a live case file (`court_case` ⨝ `notice`, `deleted_at IS NULL`) → `already_on_file`, skipped.
   Else load the candidate `(org_id, provider_case_id, purpose='discovery')` **with `FOR UPDATE`**: none → insert
   pending (savepoint; `IntegrityError` → reload); exists and belongs to another entity → skipped (ponytail: one
   entity per CNR). Always union `matched_aliases`. **Only `pending`** rows get the search fields refreshed (court,
   number, type, filing year/date, parties, `case_status`, registration/next hearing/decision dates, `retrieved_at`)
   and are re-scored with `identify.score` (`decided=is_decided(...)`); an existing `ai_explanation` is kept.
   `confirmed` / `rejected` rows are never re-scored or re-opened (D2 "rejected never resurfaces").
4. Commit per page, then for each pending candidate of that page that needs it — `identified`, or `needs_review` with
   no `ai_explanation` — `create_job(job_type="court_identification", resource_type="court_case_candidate",
   resource_id=cand.id, idempotency_key=f"court_identification:{cand.id}:{cand.identification}")`, commit,
   `dispatch_job`, commit. A FAILED identification job is re-dispatched only by a person-started run
   (`all_years=True`), never by the daily run (a machine does not re-run a job that failed on a model call).
5. Errors: `CourtSyncOff` / `ProviderBlocked` / `OutOfCredits` end the run FAILED with a plain reason (`PlainError`,
   names left `pending`); `RateLimited` (hour cap) ends it FAILED, retryable, "The hourly court-data limit was reached
   after N of M names. Search again in an hour."; any other `CourtProviderError` marks that name `failed` (note = the
   error's plain code sentence) and moves on. Results so far are kept (commit per page).
6. End: totals into metadata, one audit row `court_discovery.finished` (resource `legal_entity`, metadata `{job_id,
   searches, results, distinct, new_cnrs: [...], identified, needs_review, unlikely}`) — one per run, not per
   candidate, because `write_audit_log` holds the app-wide advisory lock until commit.

`app/jobs/tasks.py` (`_run_ai_job` chain, T073 only): `elif job.job_type == "court_discovery": run_discovery_job(db,
job)` (sync call) and `elif job.job_type == "court_identification": await run_identification_job(db, job)` (lazy
import from `app.notices.court.identification`, T074's frozen signature). `court_discovery` beat task (01:30 UTC,
schedule unchanged in `celery_app.py`) calls the new `run_all` and drops its retry branch (no lock any more).

`entities.py` (T073): `overview` builds the A3.8 `NoticeEntity` per active entity (`monitored`, `cases` = its
discovery candidates, `to_review` = pending needs_review, `confirmed`, `last_run = run_view(latest_run)`,
`pages_per_name` = mean pages of `done` names in its last finished run else `PAGES_PER_NAME_GUESS`,
`cost_30d_inr` as today); `search.price_per_search_inr` = `policy.PRICES[settings.ecourts_plan]["search"]`.
`search_now(db, user, entity_id) -> s.DiscoveryStart` → `start(all_years=True)`; gate off / key refused →
`started=False` + the existing reason. `search_names.py` (T073): `save` **never searches** (drop
`_immediate_search`; `SearchNamesSaved.search` removed); `suggest` sets `kind` (`court` → `court_record`, `rule` →
`spelling`, AI → its `kind`; any `preselected=False` → `too_broad` with note "Too broad: would match other
parties' cases.").

### A3.7 Confirmation, case files, paper attach (T074)

`app/notices/court/identification.py` (new):

```python
def confirm(db, cand_id: str, *, user: User | None, reason: str | None,
            category: tuple[str | None, str | None, str | None]) -> Notice | None
    # user None = auto. Returns the case file, or None when the candidate is no longer pending. Raises the provider's
    # typed errors (CourtProviderError, CourtSyncOff, ProviderBlocked) unchanged for the caller to map. Commits.
def reject(db, cand_id: str, *, user: User, reason: str | None) -> CourtCaseCandidate | None   # None = not pending. Commits.
async def run_identification_job(db, job: JobRun) -> None   # marks its own job
```

`confirm`, in order (no row lock across the provider call, as the old accept):

1. Read the candidate (org-scoped, `purpose='discovery'`); not pending → None. `decided = is_decided(...)`.
2. Existing `court_case` for the CNR? If it has a live case file → step 6 with that notice. Else: `decided` → build
   a `ProviderCase` from the candidate's search fields (`is_official_cnr = len(cnr) == 16 and cnr.isalnum()`, no
   hearings/orders); not decided and no row → **one** `CourtCalls(purpose="link", legal_entity_id=…).get_case(cnr)`.
   An existing row without a case file is reused with **no** call (`check_frequency` back to `daily` if stopped).
3. Lock the candidate `FOR UPDATE`, re-check pending. `matching._case_row(...)` (baseline orders). For `decided`:
   `sync_state='ok'`, `last_success_at = cand.retrieved_at`, `check_frequency='stopped'`, `stopped_reason='disposed'`,
   `disposed_on = decision_date`.
4. New `Notice` in a savepoint: `direction='received'`, `source='discovery'`, `review_state='needs_review'`,
   `legal_entity_id`, `subject = case_title(parties)[:300]`, `counterparty_name` = first party on the other side of the
   matched party, `court_case_id`, `court_match_state='linked'`, `court_match_method = 'auto_identified' | 'confirmed_by_person'`,
   `court_linked_at = now`, `court_linked_by_user_id = user.id | None`, actor columns. **Not set:** `received_on`,
   `received_via`, `served_on`, `notice_date`, `court_name`, `court_level`, `case_number`, `case_type`, `case_year`,
   `parties` (paper-only columns: source A stays apart from source B). `IntegrityError` on `uq_notice_org_court_case`
   → roll back the savepoint and use the existing case file (step 6). `history.record("notice.registered",
   kind="registered", body="Case file opened from the court record (<CNR>)")`.
5. **Decided** (D5): `status='closed'`, `closure_reason='decided'`, `closed_at=now`, `closure_note="Decided in
   court on <date>; recorded as history."`, `raised_by` / `raised_by_reason` from `raised_by.decide(...)` (pure — no
   `refresh`, so no workflow pin), `review_state='not_applicable'`; `history.record("notice.recorded_as_history",
   kind="recorded_as_history")`. No category, no routing.
   **Not decided:** category id set when given + `history.record("notice.category_set", kind="category_set",
   body="Category: <name> (Aegis, from the court record): <reason>", data={"call_id"})`, or, when None,
   `history.record("notice.category_not_set", kind="category_not_set", body="Aegis could not pick a category:
   <reason>")`; then `checks.settle_review(...)` (→ `raised_by.refresh` → `workflow.attach`; routes on pass).
   **No `CourtSyncRun(trigger="link")`** (the old second fetch).
6. Candidate: `status='confirmed'`, `decided_by='auto'|'person'`, `decided_by_user_id`, `decided_at`,
   `decision_reason`, `created_notice_id`. `history.record("notice.case_identified", kind="case_identified",
   body="Identified automatically (score 0.96)" | "Confirmed as ours by <name>", data={candidate_id, score,
   matched_aliases, decided_by, reason})` and `write_audit_log("court_identification.confirmed",
   resource_type="court_case_candidate", before={"status": "pending"}, after={"status": "confirmed", "notice_id"},
   metadata={decided_by, score, identification, thresholds, reason})`. Commit.

`reject`: lock, pending only, `status='rejected'`, `decided_by='person'`, user, time, reason; audit
`court_identification.rejected` (before/after status, metadata `{reason, score}`). Commit.

`run_identification_job`: candidate gone / not pending → SUCCEEDED no-op. `identified` → `cat = await
identify.pick_category(...)` (skipped when decided) → `confirm(user=None)`; a provider error → job FAILED via
`failure_from_exception` (candidate stays pending; Case discovery shows it with a Confirm button).
`needs_review` without explanation → `await identify.explain(...)`, commit; AI failure → job FAILED (no machine
retry). Anything else → SUCCEEDED no-op.

`app/notices/case_files.py` (new):

```python
def case_file_for(db, org_id: str, court_case_id: str) -> Notice | None   # the live notice on that case
def attach_paper(db, paper: Notice, case_file: Notice, *, actor_user_id: str | None) -> Notice   # no commit
```

`attach_paper`: move `NoticeDocument` rows and live deadlines of kind `notice` / `person` to the case file; copy
`notice_date`, `received_on`, `received_via`, `served_on`, `summary`, `reading`, `counterparty_name`,
`printed_cnr` / `court_name` / `court_level` / `case_number` / `case_type` / `case_year` (the paper's own reference)
**only where the case file's value is NULL**; `paper.merged_into_id = case_file.id`, `paper.deleted_at = now`;
`history.record` on the case file (`notice.paper_attached`, kind `paper_attached`, body "Paper notice attached from
<paper ref> (<n> files)") and on the paper (`notice.merged`, kind `merged`, body "Attached to case file <ref>");
then `settle_review(case_file)` unless the case file is closed.

Call sites (T074): `matching._link` — before `_set`, `case_file_for(...)`; another notice holds the case →
candidates marked as today, `attach_paper(notice, existing)`, return `"linked"` (an `IntegrityError` race is rolled
back by `process_pending_matches` and retried next tick). Edits in T074's other files: `checks.evaluate_checks` —
for `source == 'discovery'` with a `court_case_id`, the **entity** and **deadline** checks pass (identity is already
confirmed; the court record owns the dates, "Unavailable" is honest), reading / category checks unchanged;
`routing.select_rule(rules, notice, *, court_level=None)` reads `notice.court_level or court_level`, and
`route_notice` passes the linked case's level; `orders.attach_pdf` sets `order.retrieved_at = utcnow()` when it
stores the file; `reading.py` sets the `original` document's `document_date` (source `reading`) from the reading's
checked `notice_date` unless a person set it.

### A3.8 API (prefix `/api/v1`; A = `notice:assigned`, R = `notice:read`, U = `notice:update`, ADM = `admin_panel:access`; VIEW / EDIT = `require_screen_level("notices", …)`)

Court router (included before the notices router, so its static paths win):

| # | Method | Path | Permission | Request | Response | Errors | Audit | Task |
|---|---|---|---|---|---|---|---|---|
| 72 | GET | /notices/discovery | R + VIEW | `DiscoveryParams` (query) | 200 `DiscoveryResponse` | 403, 422 | — | T075 |
| 73 | GET | /notices/discovery/{candidate_id} | R + VIEW | — | 200 `IdentifiedCase` | 403, 404 | — | T075 |
| 74 | POST | /notices/discovery/{candidate_id}/confirm | U + EDIT | `DecisionRequest` | 200 `ConfirmResult` | 403, 404, 409 (decided already; court data switched off), 502 (key refused or provider failure) — the existing `_provider_failure` mapping | `court_identification.confirmed` + case-file history | T075 (+T074) |
| 75 | POST | /notices/discovery/{candidate_id}/reject | U + EDIT | `DecisionRequest` | 200 `IdentifiedCase` | 403, 404, 409 | `court_identification.rejected` | T075 |
| 76 | POST | /notices/entities/{entity_id}/search (changed) | U + EDIT | — | 202 `DiscoveryStart` (new run) · 200 (already running, or not started + reason) | 403, 404 | `court_discovery.started` | T075 (route) / T073 |
| 77 | GET | /notices/entities (changed) | R + VIEW | — | 200 `NoticeEntitiesOverview` (A3.9) | 403 | — | T075 (route) / T073 |
| 78 | GET | /notices/court/identification | ADM | `auto_min?`, `review_min?` (preview; a missing one = saved value) | 200 `IdentificationSettings` | 403, 422 (`review_min ≥ auto_min`, out of 0–1) | — | T075 |
| 79 | PATCH | /notices/court/identification | ADM | `IdentificationSettingsPatch` | 200 `IdentificationSettings` | 403, 422 | `court_identification.thresholds_updated` (resource `court_sync`, before/after) | T075 |
| 80 | GET | /notices/{id}/court (changed) | A + VIEW | — | 200 `CourtPanel` (orders + `retrieved_at`; candidates' status union changed) | 404 | — | T075 |
| — | POST | /notices/{id}/court/link (changed) | U + EDIT | unchanged | unchanged | unchanged | unchanged; no `link` sync run; attaches the paper when the case already has a case file (then returns the case file's panel) | T075 |
| ✕ | GET/POST | /notices/court/possible-cases, …/{id}/accept, …/{id}/dismiss | — | — | **deleted** (404) | | | T075 |

Notices router (static paths before `/{notice_id}`):

| # | Method | Path | Permission | Request | Response | Errors | Audit | Task |
|---|---|---|---|---|---|---|---|---|
| 81 | GET | /notices/cases | A + VIEW | `CaseListParams` (query) | 200 `CaseListResponse` | 422 | — | T076 |
| 82 | GET | /notices/workflows | A + VIEW | `WorkflowListParams` (query) | 200 `WorkflowListResponse` | 422 | — | T076 |
| 83 | GET | /notices/{id} (changed) | A + VIEW | — | 200 `NoticeDetail` (+ `identification`, `key_dates`, document dates, `workflow.now` fields). A merged paper notice's id returns **its case file's** detail (the page replaces the URL when `id` differs) | 404 | — | T076 |
| 84 | PATCH | /notices/{id}/documents/{document_id} | A + EDIT, owner-or-U | `DocumentPatch` | 200 `NoticeDetail` | 403, 404, 409 (closed), 422 | `notice.document_date_set` (history: before/after, kind `document_date_set`) | T076 |
| 85 | GET | /notices/summary (changed) | A + VIEW | — | 200 `NoticeSummary` (+ `tabs.review`) | — | — | T076 |
| — | PUT | /notices/search-names/{entity_id} (changed) | U + EDIT | unchanged | 200 `SearchNamesSaved` (no `search`; never calls the provider) | unchanged | unchanged (`parties.update`) | T073 (service) / T076 (schema) |
| — | POST | /notices/search-names/{entity_id}/suggest (changed) | R + VIEW | — | 200 `AliasSuggestions` (+ `kind`) | unchanged | — | T073 / T076 |
| ✕ | GET | /notices/dashboard, /notices/reports | — | — | **deleted** (D8) | | | T076 |

Scoping per endpoint: 72–75 filter `court_case_candidate.org_id == user.org_id AND purpose = 'discovery'` (+ entity
in org); 76/77 entity `org_id`; 78/79 `AdminSetting.org_id`; 81/82/83/85 `access.visible_filter`; 84
`get_visible_notice` + `require_act` + `document.notice_id == notice.id AND document.org_id == notice.org_id`.
Error copy (T075): 409 decided → "This case has already been decided."; 404 → "Case not found".

### A3.9 Pydantic (frozen)

```python
# app/notices/schemas.py — T076 writes ALL of this first (T073 and T075 import it)
IdentificationLit = Literal["identified", "needs_review", "unlikely"]
DecidedByLit = Literal["auto", "person"]
AliasKindLit = Literal["court_record", "spelling", "abbreviation", "short_form", "former_name", "too_broad"]
KeyDateLit = Literal["next_hearing", "previous_hearing", "case_filed", "notice_issued", "notice_received",
                     "reply_due", "court_retrieved"]
ClosureReasonLit = Literal["closed", "not_ours", "moved_to_intake", "decided"]                        # + decided
MatchMethodLit = Literal["cnr_verified", "case_number_match", "single_name_match", "confirmed_by_person",
                         "auto_identified"]                                                            # + auto_identified
NoticeStepKeyLit = Literal["received", "ai_read", "check_details", "assign", "acknowledge", "paper_notice",
                           "notice_sent", "response_recorded", "hearings", "close"]                    # + paper_notice

class NoticeCourtSummary(_Out):        # + (NoticeRow.court), read from the linked court_case
    court_name: str | None
    case_number: str | None
    case_type: str | None

class NoticeSummaryTabs(_Out):         # +
    review: int | None   # pending found cases in needs_review + open notices with court_match_state needs_confirmation; None without R

class NoticeDocument(_Out):            # +
    document_date: date | None
    document_date_source: Literal["reading", "person"] | None

class NoticeWorkflowNow(_Out):         # +
    needed: str | None                 # what the step needs (A3.11)
    pending: str | None                # "Then approval by <who>" when the next step is an approval
    blocked: str | None                # why it cannot move (A3.11); None = not blocked

class KeyDate(_Out):
    key: KeyDateLit
    label: str                         # "Next hearing" | "Previous hearing" | "Case filed" | "Notice issued" |
                                       # "Notice received" | "Reply due" | "Court record retrieved"
    value: date | None                 # None = "Unavailable" (court_retrieved uses `at`)
    at: datetime | None                # court_retrieved only
    source: str | None                 # "Court record" | "Entered by <name>" | "Paper notice" | <deadline source_label> | "eCourtsIndia"
    note: str | None                   # why unavailable: "No paper notice yet", "Not in the court record yet", "No court case linked", …

class CaseIdentification(_Out):
    candidate_id: str
    decided_by: DecidedByLit
    decided_by_user: NamedRef | None
    decided_at: datetime
    score: float
    matched_aliases: list[str]
    matched_party: str | None
    our_role: str | None

class NoticeDetail(NoticeRow):         # +
    identification: CaseIdentification | None   # the confirmed discovery candidate that opened this case file
    key_dates: list[KeyDate]                    # always the 7 keys, in KeyDateLit order

class DocumentPatch(BaseModel):
    document_date: date | None         # null clears; source becomes "person"

# --- entities / search names / discovery runs
class AliasSuggestion(BaseModel):      # + kind
    name: str
    source: Literal["rule", "ai", "court"]
    kind: AliasKindLit = "spelling"
    note: str | None = None
    preselected: bool = True

class EntitySearchStatus(_Out):        # +
    on: bool
    schedule: str
    reason: str | None
    price_per_search_inr: float        # one search page at the plan's price

class DiscoveryNameResult(_Out):
    name: str
    pages: int
    results: int
    state: Literal["pending", "done", "failed", "stopped"]
    note: str | None

class DiscoveryRun(_Out):
    id: str                            # job_run.id
    legal_entity_id: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    all_years: bool                    # False = the daily run (filings in the last 30 days)
    started_at: datetime | None
    finished_at: datetime | None
    names: list[DiscoveryNameResult]
    searches: int
    cost_inr: float                    # searches x price (the ledger is the exact figure)
    results: int                       # hits over every page and name
    distinct: int                      # distinct CNRs
    duplicates_merged: int             # results - distinct
    new_cases: int
    already_on_file: int
    identified: int
    needs_review: int
    unlikely: int
    failure_reason: str | None         # job failure.reason

class DiscoveryStart(_Out):
    started: bool
    reason: str | None
    run: DiscoveryRun | None

class NoticeEntity(_Out):              # replaces (possible_cases, last_search removed)
    id: str
    name: str
    aliases: list[str]
    updated_at: datetime
    added_by: NamedRef | None
    monitored: bool                    # at least one court search was started for it
    cases: int                         # its discovery candidates, any status
    to_review: int                     # pending + needs_review
    confirmed: int
    pages_per_name: float
    last_run: DiscoveryRun | None
    cost_30d_inr: float

class NoticeEntitiesOverview(_Out):    # shape unchanged
    search: EntitySearchStatus
    entities: list[NoticeEntity]

class SearchNamesSaved(BaseModel):     # `search` removed
    entity: SearchNamesEntity
    added: list[str]
    removed: list[str]

# --- boards
class CaseListParams(BaseModel):
    state: Literal["active", "history"] = "active"       # history = closed
    legal_entity_id: str | None = None
    raised_by: RaisedByLit | None = None
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=100)

class CaseConfirmation(_Out):
    by: Literal["auto", "person", "paper"]               # paper = registered from a paper notice / recorded by us
    person: NamedRef | None
    score: float | None
    at: datetime

class CaseWorkflowSummary(_Out):
    step_name: str | None
    step_index: int | None                               # 1-based index of the current step
    steps_total: int
    who: str | None
    blocked: str | None

class CasePaper(_Out):
    state: Literal["received", "awaiting", "ours_sent", "none"]
    # received: an `original` document is attached (date = received_on, may be None)
    # ours_sent: direction 'sent' (date = notice_date) · awaiting: raised_by 'them' without paper · none: otherwise
    date: date | None

class CaseRow(_Out):
    id: str
    ref: str
    title: str                                           # subject, else case_title of the linked case's parties
    source: Literal["upload", "email", "discovery", "outgoing"]
    raised_by: RaisedByLit
    legal_entity: NamedRef | None
    case_number: str | None                              # linked court case, else the notice's own reference
    court_name: str | None
    next_hearing_date: date | None                       # linked court case only
    case_status: str | None                              # linked court case only
    confirmation: CaseConfirmation
    workflow: CaseWorkflowSummary | None                 # None when closed or no notice workflow fits
    paper: CasePaper
    orders: int
    orders_downloaded: int
    status: NoticeStatusLit
    closure_reason: ClosureReasonLit | None

class CaseCounts(_Out):
    active: int
    history: int

class CaseListResponse(_Out):
    items: list[CaseRow]
    total: int
    page: int
    page_size: int
    counts: CaseCounts                                   # ignore `state`, honour the other filters

class WorkflowListParams(BaseModel):
    scope: Literal["mine", "team", "all"] = "mine"
    blocked_only: bool = False
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=100)

class WorkflowRow(_Out):
    notice_id: str
    ref: str
    title: str
    raised_by: RaisedByLit
    legal_entity: NamedRef | None
    court_name: str | None
    next_hearing_date: date | None
    workflow_name: str | None
    step_name: str
    step_index: int                                      # 1-based
    steps_total: int
    action: NowActionLit | None
    who: str | None
    needed: str | None
    blocked: str | None
    due_at: datetime | None

class WorkflowCounts(_Out):
    mine: int                                            # owner is me, or I am who the current task/approval resolves to
    team: int                                            # notice.team_id is one of my active teams
    all: int                                             # every visible open notice with a current step

class WorkflowListResponse(_Out):
    items: list[WorkflowRow]
    total: int
    page: int
    page_size: int
    counts: WorkflowCounts

# deleted: EntityLastSearch, SearchRun, NoticeDashboard, DashboardMonth, DashboardWeeks, DashboardCategory,
# DashboardOwner, DashboardAck, NoticeReports, NoticeReportItem, OpenByTeamOwner, TimeToAcknowledge, TimeToRespond,
# StaleOrFailingCase, NotOursByEntity, SpendByMonth. RaisedCounts stays (NoticeSummary.open_raised).
```

```python
# app/notices/court/schemas.py — T075
from app.notices.schemas import (CourtLevelLit, CourtParty, DecidedByLit, DiscoveryRun, IdentificationLit,
                                 NamedRef, _Out)
EvidenceSignalLit = Literal["legal_name", "exact_name", "name_with_extra_words", "similar_name_only",
                            "no_party_match", "short_alias", "several_names", "confirmed_before",
                            "rejected_before", "usual_case_type"]

class IdentificationEvidence(_Out):
    signal: EvidenceSignalLit
    detail: str
    weight: float                       # signed contribution, e.g. 0.85, -0.15

class IdentifiedCase(_Out):
    id: str
    legal_entity: NamedRef | None
    provider_case_id: str               # CNR
    title: str                          # identify.case_title(parties)
    case_number: str | None
    case_type: str | None
    court_name: str | None
    court_level: CourtLevelLit | None
    parties: list[CourtParty]
    matched_party: str | None
    matched_aliases: list[str]
    our_role: str | None
    case_status: str | None
    decided_in_court: bool              # identify.is_decided(case_status, decision_date)
    filing_date: date | None
    registration_date: date | None
    next_hearing_date: date | None
    decision_date: date | None
    retrieved_at: datetime
    score: float                        # 0 when an old row has none
    identification: IdentificationLit   # "unlikely" when an old row has none
    evidence: list[IdentificationEvidence]
    uncertainties: list[str]
    missing: list[str]
    ai_leaning: Literal["ours", "not_ours", "unsure"] | None
    ai_explanation: str | None
    status: Literal["pending", "confirmed", "rejected"]
    decided_by: DecidedByLit | None
    decided_by_user: NamedRef | None
    decided_at: datetime | None
    decision_reason: str | None
    notice_id: str | None               # the case file (created_notice_id)
    workflow_started: bool              # case file open AND workflow_id set
    created_at: datetime

class DiscoveryParams(BaseModel):
    legal_entity_id: str | None = None
    identification: IdentificationLit | None = None
    decision: Literal["pending", "decided", "all"] = "all"
    page: int = Field(1, ge=1)
    page_size: int = Field(50, ge=1, le=200)

class IdentificationCounts(_Out):       # honour legal_entity_id + decision, ignore identification
    total: int
    identified: int
    needs_review: int
    unlikely: int

class ThresholdPair(_Out):
    auto_min: float
    review_min: float

class DiscoveryResponse(_Out):
    run: DiscoveryRun | None            # latest run of legal_entity_id; None without that filter
    counts: IdentificationCounts
    thresholds: ThresholdPair
    items: list[IdentifiedCase]         # filing_date desc nulls last, then created_at desc
    total: int
    page: int
    page_size: int

class DecisionRequest(BaseModel):
    reason: str | None = Field(None, max_length=500)

class ConfirmResult(_Out):
    candidate: IdentifiedCase
    notice_id: str
    workflow_started: bool              # False for a decided case (history) or when no notice workflow fits

class ThresholdBand(_Out):
    band: IdentificationLit
    ours: int
    not_ours: int

class ThresholdValidation(_Out):
    labelled: int
    bands: list[ThresholdBand]          # identified, needs_review, unlikely
    wrong_auto: int                     # a person said not ours, but the score reaches auto_min
    missed: int                         # a person said ours, but the score is below review_min
    note: str | None

class IdentificationSettings(_Out):
    auto_min: float
    review_min: float
    validation: ThresholdValidation     # under the returned (or previewed) values

class IdentificationSettingsPatch(BaseModel):
    auto_min: float = Field(ge=0, le=1)
    review_min: float = Field(ge=0, le=1)
    # model_validator: review_min < auto_min, else 422 "The review floor must be below the automatic level."

class CourtOrder(_Out):                 # +
    retrieved_at: datetime | None
class CourtCandidate(_Out):             # status union changed
    status: Literal["pending", "linked", "confirmed", "rejected", "superseded"]
# deleted: EntityCount, PossibleCaseCounts, PossibleCasesResponse
```

### A3.10 TypeScript (frozen; `frontend/src/lib/types.ts` + `endpoints.ts`, T069 only — copy exactly)

```ts
// ---- Notices v3 (plan Addendum A3) ----
export type CaseIdentificationClass = "identified" | "needs_review" | "unlikely";
export type CandidateDecidedBy = "auto" | "person";
export type AliasKind = "court_record" | "spelling" | "abbreviation" | "short_form" | "former_name" | "too_broad";
export type EvidenceSignal =
  | "legal_name" | "exact_name" | "name_with_extra_words" | "similar_name_only" | "no_party_match"
  | "short_alias" | "several_names" | "confirmed_before" | "rejected_before" | "usual_case_type";
export type KeyDateKey =
  | "next_hearing" | "previous_hearing" | "case_filed" | "notice_issued" | "notice_received" | "reply_due" | "court_retrieved";

// changed unions
// NoticeClosureReason = "closed" | "not_ours" | "moved_to_intake" | "decided";
// CourtMatchMethod = "cnr_verified" | "case_number_match" | "single_name_match" | "confirmed_by_person" | "auto_identified";
// NoticeStepKey: add "paper_notice" (after "acknowledge")
// CourtCandidate.status = "pending" | "linked" | "confirmed" | "rejected" | "superseded";

// changed interfaces
// NoticeCourtSummary: add  court_name: string | null; case_number: string | null; case_type: string | null;
// NoticeSummary.tabs: add  review: number | null;
// NoticeDocument: add  document_date: ISODate | null; document_date_source: "reading" | "person" | null;
// NoticeWorkflowView.now: { step_id: string; action: NoticeNowAction | null; can_act: boolean;
//                           needed: string | null; pending: string | null; blocked: string | null } | null;
// NoticeDetail: add  identification: CaseIdentification | null; key_dates: KeyDate[];
// CourtOrder: add  retrieved_at: ISODateTime | null;
// AliasSuggestion: { name: string; source: "rule" | "ai" | "court"; kind: AliasKind; note: string | null; preselected: boolean }
// NoticeEntitiesOverview.search: add  price_per_search_inr: number;
// SearchNamesSaved: { entity: SearchNamesEntity; added: string[]; removed: string[] }   (search removed)
// removed: NoticeDashboard, NoticeDashboardParams, NoticeReports, NoticeReportItem, PossibleCaseCounts,
//          PossibleCasesResponse, PossibleCasesFilters, SearchRun   (RaisedCounts stays)

export interface KeyDate {
  key: KeyDateKey; label: string; value: ISODate | null; at: ISODateTime | null; source: string | null; note: string | null;
}
export interface CaseIdentification {
  candidate_id: ID; decided_by: CandidateDecidedBy; decided_by_user: NamedRef | null; decided_at: ISODateTime;
  score: number; matched_aliases: string[]; matched_party: string | null; our_role: string | null;
}
export interface DocumentPatch { document_date: ISODate | null }

export interface DiscoveryNameResult { name: string; pages: number; results: number; state: "pending" | "done" | "failed" | "stopped"; note: string | null }
export interface DiscoveryRun {
  id: ID; legal_entity_id: ID; status: "queued" | "running" | "succeeded" | "failed" | "cancelled"; all_years: boolean;
  started_at: ISODateTime | null; finished_at: ISODateTime | null; names: DiscoveryNameResult[];
  searches: number; cost_inr: number; results: number; distinct: number; duplicates_merged: number;
  new_cases: number; already_on_file: number; identified: number; needs_review: number; unlikely: number;
  failure_reason: string | null;
}
export interface DiscoveryStart { started: boolean; reason: string | null; run: DiscoveryRun | null }
export interface NoticeEntity {   // replaces
  id: ID; name: string; aliases: string[]; updated_at: ISODateTime; added_by: NamedRef | null;
  monitored: boolean; cases: number; to_review: number; confirmed: number; pages_per_name: number;
  last_run: DiscoveryRun | null; cost_30d_inr: number;
}
export interface NoticeEntitiesOverview {   // replaces
  search: { on: boolean; schedule: string; reason: string | null; price_per_search_inr: number };
  entities: NoticeEntity[];
}

export interface IdentificationEvidence { signal: EvidenceSignal; detail: string; weight: number }
export interface IdentifiedCase {
  id: ID; legal_entity: NamedRef | null; provider_case_id: string; title: string;
  case_number: string | null; case_type: string | null; court_name: string | null; court_level: CourtLevel | null;
  parties: CourtParty[]; matched_party: string | null; matched_aliases: string[]; our_role: string | null;
  case_status: string | null; decided_in_court: boolean;
  filing_date: ISODate | null; registration_date: ISODate | null; next_hearing_date: ISODate | null; decision_date: ISODate | null;
  retrieved_at: ISODateTime; score: number; identification: CaseIdentificationClass;
  evidence: IdentificationEvidence[]; uncertainties: string[]; missing: string[];
  ai_leaning: "ours" | "not_ours" | "unsure" | null; ai_explanation: string | null;
  status: "pending" | "confirmed" | "rejected"; decided_by: CandidateDecidedBy | null; decided_by_user: NamedRef | null;
  decided_at: ISODateTime | null; decision_reason: string | null; notice_id: ID | null; workflow_started: boolean;
  created_at: ISODateTime;
}
export interface DiscoveryParams {
  legal_entity_id?: ID; identification?: CaseIdentificationClass; decision?: "pending" | "decided" | "all"; page?: number; page_size?: number;
}
export interface IdentificationCounts { total: number; identified: number; needs_review: number; unlikely: number }
export interface ThresholdPair { auto_min: number; review_min: number }
export interface DiscoveryResponse {
  run: DiscoveryRun | null; counts: IdentificationCounts; thresholds: ThresholdPair;
  items: IdentifiedCase[]; total: number; page: number; page_size: number;
}
export interface DecisionRequest { reason?: string | null }
export interface ConfirmResult { candidate: IdentifiedCase; notice_id: ID; workflow_started: boolean }
export interface ThresholdValidation {
  labelled: number; bands: { band: CaseIdentificationClass; ours: number; not_ours: number }[];
  wrong_auto: number; missed: number; note: string | null;
}
export interface IdentificationSettings { auto_min: number; review_min: number; validation: ThresholdValidation }
export interface IdentificationSettingsPatch { auto_min: number; review_min: number }

export interface CaseListParams { state?: "active" | "history"; legal_entity_id?: ID; raised_by?: NoticeRaisedBy; page?: number; page_size?: number }
export interface CaseRow {
  id: ID; ref: string; title: string; source: NoticeSource; raised_by: NoticeRaisedBy; legal_entity: NamedRef | null;
  case_number: string | null; court_name: string | null; next_hearing_date: ISODate | null; case_status: string | null;
  confirmation: { by: "auto" | "person" | "paper"; person: NamedRef | null; score: number | null; at: ISODateTime };
  workflow: { step_name: string | null; step_index: number | null; steps_total: number; who: string | null; blocked: string | null } | null;
  paper: { state: "received" | "awaiting" | "ours_sent" | "none"; date: ISODate | null };
  orders: number; orders_downloaded: number; status: NoticeStatus; closure_reason: NoticeClosureReason | null;
}
export interface CaseListResponse { items: CaseRow[]; total: number; page: number; page_size: number; counts: { active: number; history: number } }
export interface WorkflowListParams { scope?: "mine" | "team" | "all"; blocked_only?: boolean; page?: number; page_size?: number }
export interface WorkflowRow {
  notice_id: ID; ref: string; title: string; raised_by: NoticeRaisedBy; legal_entity: NamedRef | null;
  court_name: string | null; next_hearing_date: ISODate | null; workflow_name: string | null;
  step_name: string; step_index: number; steps_total: number; action: NoticeNowAction | null;
  who: string | null; needed: string | null; blocked: string | null; due_at: ISODateTime | null;
}
export interface WorkflowListResponse {
  items: WorkflowRow[]; total: number; page: number; page_size: number; counts: { mine: number; team: number; all: number };
}
```

`frontend/src/lib/endpoints.ts` (T069):

```ts
// noticesApi — add / change / remove
cases: (params: CaseListParams = {}) => apiFetch<CaseListResponse>(`/notices/cases${qs(params as Record<string, unknown>)}`),
workflows: (params: WorkflowListParams = {}) => apiFetch<WorkflowListResponse>(`/notices/workflows${qs(params as Record<string, unknown>)}`),
setDocumentDate: (id: ID, docId: ID, payload: DocumentPatch) =>
  apiFetch<NoticeDetail>(`/notices/${id}/documents/${docId}`, { method: "PATCH", body: payload }),
searchEntity: (entityId: ID) => apiFetch<DiscoveryStart>(`/notices/entities/${entityId}/search`, { method: "POST" }), // type changed
// removed: dashboard, reports
// courtApi — add / remove
discovery: (params: DiscoveryParams = {}) => apiFetch<DiscoveryResponse>(`/notices/discovery${qs(params as Record<string, unknown>)}`),
discoveryCase: (candidateId: ID) => apiFetch<IdentifiedCase>(`/notices/discovery/${candidateId}`),
confirmCase: (candidateId: ID, payload: DecisionRequest = {}) =>
  apiFetch<ConfirmResult>(`/notices/discovery/${candidateId}/confirm`, { method: "POST", body: payload }),
rejectCase: (candidateId: ID, payload: DecisionRequest = {}) =>
  apiFetch<IdentifiedCase>(`/notices/discovery/${candidateId}/reject`, { method: "POST", body: payload }),
identificationSettings: (preview: Partial<ThresholdPair> = {}) =>
  apiFetch<IdentificationSettings>(`/notices/court/identification${qs(preview as Record<string, unknown>)}`),
saveIdentificationSettings: (payload: IdentificationSettingsPatch) =>
  apiFetch<IdentificationSettings>("/notices/court/identification", { method: "PATCH", body: payload }),
// removed: possibleCases, acceptCase, dismissCase
```

### A3.11 Case file and workflow read model (T076) — `notices/workflow.py`, `service.py`, `boards.py`

- `NOTICE_STEP_KEYS` + `paper_notice`: **done** when an `original` document is on the notice (who = received-via
  label, else "Uploaded"; done_at = `received_on`, else that document's `created_at`); otherwise **skipped** with note
  "Not received yet" — it never blocks (a court-found case may never get paper, and option C has no "skip step").
  `workflows/builtin.py`: "Notice — filed against us" gets `_sys("paper_notice", "Paper notice")` after Acknowledge.
- `received` for `source='discovery'`: who = "Aegis · score 0.96" (auto) or the confirming person's name.
- `attach` is a no-op for a closed notice; `view` returns `steps: []`, `now: None` when `closure_reason == 'decided'`.
- `now.needed` — system steps: `check_details` "Check what Aegis read and confirm the category." · `assign` "An owner
  for this case." · `acknowledge` "The owner confirms they have it." · `notice_sent` "Send the notice and mark it
  sent." · `response_recorded` "Record the reply that was filed or sent." · `hearings` "Follow the hearings until the
  court decides." · `close` "Close the case when nothing is left to do."; tasks / approvals: `config.instructions`.
- `now.pending` — the next step after `now`, when it is an approval: "Then approval by `<who>`".
- `now.blocked` (first rule that holds, else None): `check_details` with failed checks → "Details need checking: "
  + joined labels (reading "the notice could not be read", entity "which of our entities it is for", category "no
  category set", deadline "no deadline counted", court_case "the court case is not confirmed") · `assign` with
  `routed_via == 'none'` → "No routing rule or team could take it. An admin must add a routing rule or a default
  team." · `acknowledge` past `ack_due_at` → "Not acknowledged in time (due `<date time>`)." · task/approval resolving
  to nobody → "Nobody is set to do this step: the team has no lead or members." · task/approval current longer than
  its `sla_hours` (48 h when unset) since the previous step finished → "Waiting for `<who>` for `<n>` days." ·
  `hearings` with the case's `sync_state` in stale / failing / not_verified → "Court data is out of date (last
  checked `<date>`)."
- `service.serialize_detail`: `key_dates` (7, never substituted): next_hearing ← `court_case.next_hearing_date`
  ("Court record"), else the active person-typed court fact ("Entered by `<name>`"), else None (note "Not in the court
  record yet" / "No court case linked"); previous_hearing ← `last_hearing_date`; case_filed ← `court_case.filing_date`
  (full date); notice_issued ← `notice.notice_date` ("Paper notice" when it equals the reading's value, else "Entered by
  `<reviewer or creator>`"; None note "No paper notice yet" for a court-found case without paper); notice_received ←
  `notice.received_on` (same source rule; court-found without paper → None, "No paper notice yet"); reply_due ← the
  earliest live deadline of kind notice / order / person (source = its `source_label`); court_retrieved ←
  `court_case.last_success_at` ("eCourtsIndia"). `identification` from the confirmed candidate with
  `created_notice_id = notice.id`. Document rows carry `document_date` / `document_date_source`.
- `service.get_detail`: not visible → look up `Notice.id == id AND org_id AND merged_into_id IS NOT NULL` → return
  `get_detail(merged_into_id)` (visibility applies to the case file); else 404.
- `service.set_document_date`: visible + `require_act` + open; sets date + source `person`; history `notice.document_date_set`.
- `service.summary`: `tabs.review` as defined; `possible_cases` stays (pending discovery candidates).
- `boards.cases(db, user, p)`: `visible_filter` notices, state active = `status != 'closed'`, history = closed; order
  by linked case `next_hearing_date` asc nulls last, then `created_at` desc; `workflow` from `workflow.view` for the
  page's rows only. `boards.workflows(db, user, p)`: visible open notices (ponytail: at most 500, newest first; the
  tracker is computed per notice on read — store the current step on the notice if this gets slow), keep those with
  `view.now`, scope filter, `blocked_only`, sort by `now` step `due_at`, else next hearing, nulls last; page in Python;
  counts over the same set.

### A3.12 Frontend (T069, T077–T083) — pages, routes, redirects

```
/notices                    page.tsx: legacyTarget(query) → that URL; else can_see_all && no monitored entity → /notices/entities;
                            else → /notices/workflows                                                         T069
NoticesHeader (_header.tsx) title "Notices", description "Court cases and legal notices for the companies we monitor,
                            from finding them to resolving them.", buttons "Record a notice we sent" / "Upload a paper notice";
                            NoticesNav = the 5 numbered steps with › separators (steps 1–3 only for can_see_all;
                            counts: Human review = tabs.review, Active workflows = tabs.mine); StaleBar stays      T069
/notices/entities           1 · Monitored entities (cards: name · N names · N cases · N to review | searched <when>) +
                            "Add a company or person to monitor" (resolve → create); Find names: tick list (legal name fixed,
                            confirmed names ticked, suggestions ticked by preselected, kind badge, why/note), Add box,
                            "Searches every year the court site has, for each name. Estimated N searches, about ₹X."
                            (N = ceil(ticked × pages_per_name), X = N × price_per_search_inr), "Confirm names and search courts"
                            = searchNames.save → searchEntity → /notices/discovery?entity=<id>; ?entity= preselects    T077
/notices/discovery          2 · entity select; run header (status / when / names / all years / results / distinct /
                            duplicates merged / counts; polls entities every 3 s while queued|running and shows
                            "name i of n · page p"); pills All / Identified / Needs review / Unlikely (counts);
                            Pending and decided | Pending only; table Case (title, number · our side) · Court ·
                            Matched name · Filed · Next hearing · Status · Identification (class · score + note);
                            null dates read "Unavailable"; row → /notices/review?candidate=<id>; "Search again"
                            (confirm dialog with the estimate)                                                   T078
/notices/review             3 · queue = discovery(identification=needs_review, decision=pending, page_size=200);
                            ?candidate= opens any case; "Case i of n · entity", Previous / Skip; threshold legend
                            from `thresholds`; Why it may be ours (evidence > 0), Why Aegis is unsure (uncertainties +
                            negative evidence), Missing, Aegis's reading (ai_explanation, else "Aegis has not explained
                            this one yet."); Not ours (optional reason) / Confirm, it is ours (optional reason) → next;
                            right: court record panel (court, parties with ours marked, filed, next/previous hearing
                            "Unavailable", status, "eCourtsIndia · retrieved <when>"); below: "Paper notices to match"
                            = noticesApi.list({tab: "confirm_match"}) rows → /notices/{id}?tab=court             T079
/notices/cases              4 · Active N / Decided (history) N; entity select; Anyone / Against us / By us;
                            "One case, one workflow"; columns Case · Next hearing · Confirmed · Workflow · Paper notice ·
                            Court documents; row → /notices/{id}                                                 T080
/notices/workflows          5 · Mine / My team / All (counts); Only blocked; "Sorted by what is due first"; columns
                            Case · Next hearing · Stage (step i of n) · Next action (who, or "Blocked: …" in danger) · Due;
                            StaleBar; row → /notices/{id}                                                        T081
/notices/[id]               case file: replace URL when n.id ≠ id (merged paper); Breadcrumbs Confirmed cases › ref;
                            header (raised-by chip, court status chip, entity · "identified automatically, score 0.96" /
                            "confirmed by X", title, case type · number · court; Ask Legal for help, More);
                            CaseTracker: strip + Now panel (Now / Who / Needed / Pending / Blocked "No" or reason +
                            the existing one primary button + Draft reply when allowed); tabs ?tab=overview (default) |
                            document | court | activity | requests; overview = _case-overview.tsx: Key dates table
                            (Date · Value · Source; "Unavailable" + note when null; Next hearing first and prominent),
                            A · Original notice (paper docs: document date, received date + via, sender, Open; "Attach
                            the notice when it arrives" when none), B · Court case (status, parties with "(us)",
                            hearings, "Retrieved <when>"), C · Case documents (orders: "Dated <order_date> · retrieved
                            <retrieved_at>" Open, or "not downloaded" Download with the existing price confirm);
                            document tab gains the document-date edit (setDocumentDate); _reading-panel loses the
                            add-as-alias offer (link "Edit names on Entities" → /notices/entities?entity=<id>);
                            court tab shows the full filing date (from key_dates.case_filed)                    T082
Admin → Court data          "How cases are identified" card: auto / review inputs, preview table from
                            identificationSettings(preview) (bands × ours / not ours, wrong_auto, missed, note), Save
                            (saveIdentificationSettings); copy "Applies to cases found from now on; Search again
                            re-checks pending ones."                                                              T083
Admin → Parties             alias editor replaced by the read-only alias list + "Edit search names in Notices → Entities"
                            (/notices/entities?entity=<id>)                                                       T083
```

Redirects (client `router.replace`): `/notices?waiting=new_cases` → `/notices/discovery`; `?waiting=to_check` →
`/notices/review`; `?waiting=mine` → `/notices/workflows?scope=mine`; old `?tab=needs_review|confirm_match` →
`/notices/review`; `?tab=possible_cases` → `/notices/discovery`; `?tab=mine` → `/notices/workflows?scope=mine`;
`?tab=closed` → `/notices/cases?state=history`; any other old filter → `/notices/cases` (keeping `raised_by`,
`legal_entity_id`); `/notices/triage?queue=possible_cases` → `/notices/discovery`, other queues → `/notices/review`;
`/notices/register` → `/notices/cases` (same kept params, `view=closed` → `state=history`); `/notices/reports` →
`/notices` (exists); `/notices/[id]/review` and `/match` unchanged. `shared.ts` (T069) adds `UNAVAILABLE`,
`dateOrUnavailable(iso)`, `IDENTIFICATION_LABEL` / `IDENTIFICATION_CLASS` (success / warning / slate tokens),
`ourSide(c)` ("We are the respondent" for identified/needs_review, "Named as respondent" for unlikely, "Our side is
not stated"), `caseNote(c)` (confirmed + workflow → "Workflow started"; decided_in_court + confirmed → "History, no
workflow"; pending identified → "Starting workflow…"; needs_review → first uncertainty; rejected → "Not ours").
`lib/workflow-types.ts` (T083): `NOTICE_STEP_LABEL.paper_notice = "Paper notice attached"`. `ui.tsx` is **not**
touched: the five-step nav is feature-private (`notices/_nav.tsx`, Link + ChevronRight, existing `brand-*` /
`slate-*` tokens); every primitive used (Card, Badge, Button, Tabs, Table/THead/TH/TR/TD, Select, Input, Textarea,
Modal, useConfirm, EmptyState, MessageBar, Spinner, SkeletonRows, Breadcrumbs, LoadError, PageHeader) exists —
confirm each export before use. No `bg-white`, no hard-coded colours.

### A3.13 D7 dev reset (T084) — `app/notices/court/reset_dev.py`; the orchestrator runs it

```
docker compose exec backend python -m app.notices.court.reset_dev            # dry run: prints, deletes nothing
docker compose exec backend python -m app.notices.court.reset_dev --apply    # deletes, one transaction per org
```

Refuses (exit 2) when `settings.environment == "production"`. Per org, prints counts and the first 50 ids:
court-search candidates (`purpose='discovery'`, any status) · court-search notices (`source='discovery'`, incl.
soft-deleted) with their deadlines, events, documents, court facts, match candidates and workflow pins · notices
skipped because of `legal_hold` · intake requests that will be unlinked (FK `SET NULL`) · orphaned court cases (no
notice left) with their orders (downloaded files counted), sync runs and change rows · kept: audit log, provider
spend ledger (its links are cleared by the FKs). `--apply` deletes in FK order (candidates → deadlines / events /
court facts / documents → notices → orphan cases' changes / orders / sync runs → cases), writes one audit row
`notices.dev_reset` (resource `court_sync`, metadata = the counts), commits, then deletes stored bytes of removed
documents and order PDFs (best-effort, logged). Idempotent: a second run prints "Nothing to delete." Order of
operations for the orchestrator: apply `0089` → dry run → show the user → `--apply` → the user presses "Confirm
names and search courts" (a real, paid search; never an agent).

### A3.14 Path mapping and tasks (T068+)

Hotspots, serialized by ownership: `backend/app/models.py` (not touched) · `backend/app/jobs/tasks.py` (T073 only) ·
Celery beat in `celery_app.py` (not touched) · `frontend/src/lib/types.ts` + `endpoints.ts` (T069 only) ·
`frontend/src/components/ui.tsx` (not touched) · `notices/schemas.py`, `service.py`, `routes.py`, `workflow.py`
(T076 only) · `court/schemas.py`, `court/service.py`, `court/routes.py` (T075 only). One migration (T068). Every
backend test runs against `legal_clm_test` with mocks on (`conftest.py`); no task makes a paid call or touches the
dev database. Test docstrings name the failure mode they guard. In the table, `notices/…` means
`frontend/src/app/(app)/notices/…` and `admin/…` means `frontend/src/app/(app)/admin/…`.

| Task | Agent | dependsOn | Wave | Files (exact) | Tests (must pass) |
|---|---|---|---|---|---|
| T068 | db-engineer | — | 1 | `backend/alembic/versions/0089_notice_case_files.py` (new), `backend/app/notices/models.py`, `backend/app/notices/court/models.py` | upgrade / `downgrade -1` / upgrade on `legal_clm_test` (then `make test-db`); the pre-check raises on two live notices sharing a case (a test that seeds the pair and runs the check function); status data mapped both ways; `ruff`. Expected red until T073/T075: tests that call the old accept / dismiss / possible-cases code |
| T069 | frontend-dev | — | 1 | `frontend/src/lib/types.ts`, `frontend/src/lib/endpoints.ts`, `notices/shared.ts` + `shared.test.ts`, `notices/_links.ts` + `_links.test.ts`, `notices/_nav.tsx` + `_nav.test.tsx`, `notices/_header.tsx`, `notices/page.tsx` (landing), `notices/register/page.tsx` (redirect), `notices/triage/page.tsx` + `page.test.tsx`; delete `notices/_waiting.tsx` + test, `_coming-up.tsx`, `_dashboard-charts.tsx` + test, `_dashboard-lists.tsx`, `_possible-cases.tsx` + test, `_attention-strip.tsx` + test, `_filters.tsx` + test, `_notice-table.tsx` + test, `page-stale.test.tsx`; minimal compile one-liners under `notices/entities/**` and `notices/[id]/**` forced by the type changes (each file's rework belongs to its later task) | vitest: nav steps per viewer + counts, landing picks entities / workflows, every redirect target above, `ourSide` / `caseNote` / `dateOrUnavailable`; `npm run typecheck` |
| T070 | backend-dev | — | 1 | `backend/app/ai/schemas.py`, `backend/app/ai/agent_catalog.py`, `backend/app/ai/prompt_versions.py`, `backend/app/ai/gateway/features.py`, `backend/app/integrations/_claude_mock.py`; test `backend/tests/test_notice_case_agents.py` (new) | each mock payload validates against its output model; both agents in `all_agents()` and the feature registry; prompt keys present; `test_agent_catalog.py`, `test_ai_gateway*.py` green |
| T071 | backend-dev | — | 1 | `backend/app/integrations/ecourts.py`, `backend/app/integrations/_ecourts_mock.py`, `backend/app/notices/court/provider_calls.py`, `backend/app/notices/court/policy.py`; edit `backend/tests/test_ecourts_provider.py`, `test_court_provider_calls.py` | live client (httpx MockTransport) sends `page`, `pageSize=200`, `sortBy`, no `filingDateFrom` when none; parses totals / `hasNextPage` / the 4 search fields; `search()` still returns page 1; `_parse_case` still parses (no duplicate kwargs); mock pages deterministically; one billed ledger row per page with purpose + entity |
| T072 | backend-dev | T068, T070 | 2 | `backend/app/notices/court/identify.py` (new); test `backend/tests/test_case_identification_rules.py` (new) | every row of the A3.4 tables incl. boundaries 0.85 / 0.50 inclusive, clamp, short-alias rules, person-only history signals; `case_title`; `is_decided`; thresholds default / save; `validation` counts person labels only; `pick_category_sync` returns None for a key outside the org's active categories and on AI failure (never raises); `explain` stores leaning / text / call id (mock) |
| T076 | backend-dev | T068 | 2 | `backend/app/notices/schemas.py` (all of A3.9's notices part, first), `backend/app/notices/workflow.py`, `backend/app/notices/boards.py` (new), `backend/app/notices/service.py`, `backend/app/notices/routes.py` (rows 81–85; delete dashboard / reports), delete `backend/app/notices/reports.py`, `backend/app/workflows/builtin.py`; tests `backend/tests/test_notice_boards.py` (new), `test_notice_key_dates.py` (new), edit `test_notice_workflow.py`, `test_notice_raised_by.py` (drop dashboard), `test_notice_admin.py` (drop reports), `test_notice_search_reports.py` (drop reports), delete `test_notice_dashboard.py` | cases active / history / filters / counts / confirmation / paper / orders; workflows scope mine / team / all, blocked_only, due order; `paper_notice` done / skipped; decided → empty view, attach no-op; each `needed` / `pending` / `blocked` rule; key dates sources + "Unavailable" notes, court-found `notice_received` stays None; document date PATCH (owner-or-U, 403, 409 closed, history row); merged id returns the case file; `tabs.review`; dashboard / reports 404; `test_contract_workflow_library.py` green |
| T084 | backend-dev | T068 | 2 | `backend/app/notices/court/reset_dev.py` (new); test `backend/tests/test_notice_dev_reset.py` (new) | dry run deletes nothing and lists exactly the set; `--apply` deletes it in FK order, keeps audit + ledger, writes `notices.dev_reset`; legal-hold notice and its case kept; production refused; second run is a no-op |
| T077 | frontend-dev | T069 | 2 | `notices/entities/page.tsx`, `_entity-list.tsx`, `_entity-detail.tsx`, `page.test.tsx` | monitored list + counts; add (resolve → create); tick list defaults (confirmed ticked, `preselected`), kind badges; estimate = ceil(ticked × pages_per_name) × price; confirm calls save then searchEntity then navigates; search off reason; `?entity=` preselects; non-`can_see_all` → `/notices/workflows`; typecheck |
| T078 | frontend-dev | T069 | 2 | `notices/discovery/page.tsx` (new), `notices/discovery/_discovery-table.tsx` (new), `notices/discovery/page.test.tsx` (new) | run header + polling while running; pills send `identification`; pending-only sends `decision=pending`; "Unavailable" for null dates; notes via `caseNote`; Search again confirms with the estimate; row link; typecheck |
| T079 | frontend-dev | T069 | 2 | `notices/review/page.tsx` (new), `notices/review/_review-case.tsx` (new), `notices/review/page.test.tsx` (new) | queue order + Previous / Skip; `?candidate=` loads one; evidence / uncertainties / missing / AI text split as specified; confirm + reject (reason optional) call the API and advance; 409 shows the message; paper-match list links to `?tab=court`; typecheck |
| T080 | frontend-dev | T069 | 2 | `notices/cases/page.tsx` (new), `notices/cases/page.test.tsx` (new) | tabs send `state`; entity + raised-by filters; confirmation / workflow / paper / documents cells per shape; typecheck |
| T081 | frontend-dev | T069 | 2 | `notices/workflows/page.tsx` (new), `notices/workflows/page.test.tsx` (new) | scope tabs + counts; Only blocked sends `blocked_only`; blocked reason in danger tone; due column; StaleBar; typecheck |
| T082 | frontend-dev | T069 | 2 | `notices/[id]/page.tsx` + `page.test.tsx`, `_case-tracker.tsx` + test, `_case-overview.tsx` (new) + `_case-overview.test.tsx` (new), `_header.tsx` + test, `_reading-panel.tsx` + test, `_order-documents.tsx` + test, `_document-tab.tsx`, `_court-panel.tsx` + test | URL replaced for a merged id; Now panel rows incl. Blocked "No" / reason; key dates in order with "Unavailable" + note; A / B / C apart with document + retrieval dates; document-date edit; no add-as-alias; full filing date; default tab overview; typecheck |
| T083 | frontend-dev | T069 | 2 | `frontend/src/app/(app)/admin/_court-data.tsx`, `admin/_court-data.test.tsx` (new), `admin/_parties-register.tsx` + `_parties-register.test.tsx`, `frontend/src/lib/workflow-types.ts` + `workflow-types.test.ts` | preview refetches on input, Save sends both values, 422 message shown; parties shows aliases read-only + Entities link; `NOTICE_STEP_LABEL` has 10 keys; typecheck |
| T073 | backend-dev | T071, T072, T076 | 3 | `backend/app/notices/court/discovery.py`, `backend/app/jobs/tasks.py` (two chain branches + `court_discovery` beat body), `backend/app/notices/entities.py`, `backend/app/notices/search_names.py`; tests rewrite `backend/tests/test_court_discovery.py`, edit `test_notice_entities.py`, `test_notice_search_names.py` | pages until `has_next` false; loop guard and page-safety notes; duplicates by CNR with every alias; search fields kept; rejected / confirmed never re-scored; on-file CNR skipped; identification jobs queued once per (candidate, class), FAILED ones only by a person-started run (dispatch patched); hour cap → plain failure, results kept; a failing name does not stop the run; gate off → not started; daily `run_all` covers monitored entities only with the 30-day floor; metadata / progress / one audit row; overview fields; search-now 202 / 200 running / off reason / 403 / 404; save never calls the provider; alias kinds incl. too_broad |
| T074 | backend-dev | T072 | 3 | `backend/app/notices/court/identification.py` (new), `backend/app/notices/case_files.py` (new), `backend/app/notices/court/matching.py`, `backend/app/notices/checks.py`, `backend/app/notices/routing.py`, `backend/app/notices/court/orders.py`, `backend/app/notices/reading.py`; tests `backend/tests/test_case_confirmation.py` (new), `test_case_file_paper.py` (new), edit `test_court_matching.py`, `test_notice_routing_ack.py` | auto confirm → exactly one case file, exactly one `case` ledger row, no `link` sync run, raised_by from our role, AI category (patched), routed with the case's court level, workflow pinned, paper columns and `received_on` NULL; decided → closed `decided`, no call, no pin, no owner, case stopped; redelivered job no-op; `IntegrityError` race attaches; category failure → `needs_review` with `category` failed, not routed, history sentence; provider error → job FAILED, candidate pending; explain job; reject + reason, audit; paper merge moves documents + deadlines, copies only NULL fields, soft-deletes with `merged_into_id`, history on both; paper to a case without a case file becomes it; court-found entity / deadline checks pass; `retrieved_at` set on PDF store; reading sets the original's document date |
| T075 | backend-dev | T073, T074, T076 | 4 | `backend/app/notices/court/schemas.py`, `backend/app/notices/court/service.py`, `backend/app/notices/court/routes.py`; tests `backend/tests/test_court_identification_api.py` (new), edit `test_court_panel_refresh.py`, `test_court_failures.py` | rows 72–80: filters, counts (ignore `identification`), thresholds in the response, `run` only with an entity; confirm 200 → case file + `ConfirmResult`, 409 decided, 409 off / 502 provider mapping, 404 other org, 403 without U / EDIT; reject; thresholds preview + PATCH 422 / 403 + audit; possible-cases paths gone; court link no longer queues a `link` run and merges into an existing case file; full `ruff` + notices / court / eCourts / workflow / intake suites |
| T085 | qa-engineer | all | 5 | `specs/018-legal-notice-court-sync/verification.md` (A3 section) | Brief §1–§9 and D1–D8 checked: API level on `legal_clm_test` (mocks on); browser walk-through on the dev stack **only after** the orchestrator's D7 reset and the user's own search — no QA action may start a paid search, a confirm that fetches a case, or an order download on dev; every redirect; every button on the five steps and the case file; CI trio (`ruff check .`, `alembic upgrade head`, `pytest -q`) + `npm run typecheck` + `npm run test` |

### A3.15 Traceability

| Brief / decision | Component |
|---|---|
| §1 entity first, AI aliases incl. former names, confirm separate from cases | `search_names` (kinds, prompt), `PUT search-names` no search, Entities page (T070, T073, T077) |
| §2 discovery: all cases incl. history, duplicates, matched alias, consistent fields, dates "unavailable" | `search_page` paging, discovery job merge + `matched_aliases` + search fields, Case discovery page (T071, T073, T078) |
| §3 score/class, evidence, uncertainty, missing, thresholds configurable + validated | `identify.score`, `IdentifiedCase`, Human review page, thresholds API + Admin card (T072, T075, T079, T083) |
| §4 automatic workflow, no "Create notice", A/B/C together but apart | `identification.confirm`, `run_identification_job`, `attach_paper`, case file overview (T074, T082) |
| §5 routing, stage, who next, needed, pending, blocked + why, one workflow per case | `checks.settle_review` → `route_notice` / `workflow.attach`; `now.needed/pending/blocked`; `uq_notice_org_court_case` (T068, T074, T076) |
| §6 five sections, no dashboard | `_nav.tsx`, five pages, Home deleted (T069, T077–T081) |
| §7 seven dates, never substituted | `key_dates`, `document_date`, `retrieved_at`, `received_on` no longer invented (T068, T074, T076, T082) |
| §8 traceability, missing info, failed retrievals, duplicates, uncertain AI, audit of AI + people | evidence on the candidate, run notes, job failures, `court_identification.*` + `court_discovery.*` audit rows, `ai_call_id`, case-file history (T073–T076) |
| §9 every button works | T085 |
| D1–D8, defaults | A3.0 |

### A3.16 Decisions (with the rejected alternative)

- **The candidate table is the identification table.** It already holds one row per CNR per org (`uq_candidate_discovery`, so a rejected case can never return) and the match candidates. Rejected: a new `case_identification` table (a second place for the same question, plus a copy step).
- **A discovery run is a `JobRun`.** Progress, failure outcomes, the Jobs page and reclaim come for free; the entity's "last search" stops being guessed from ledger timestamps. Rejected: a `court_discovery_run` table.
- **Confirmation and AI explanation run as one small job per candidate**, not inside the search. A full-history sweep plus get_case + AI per case would pass Celery's 720 s soft limit; per-candidate jobs are each exactly-once (idempotency key + row lock + unique index) and fail alone. Rejected: doing them inline in the discovery job.
- **The category is picked from the search row, before get_case**, so the person path calls the AI with `structured_sync` and the job path with `await`, and no transaction is held open across an AI call. Rejected: picking after get_case inside the locked transaction.
- **A decided case is recorded from the search row with no case-detail call** (D5): a history sweep could auto-confirm hundreds of disposed cases at ₹1.50 each for data nobody acts on; Refresh on the case page fetches the full record on request. Rejected: fetching the detail for every confirmed case.
- **The paper notice merges into the case file** (documents, deadlines and paper-only dates move; the paper row is soft-deleted with `merged_into_id`, and its old URL opens the case file). Rejected: keeping two notices on one case (breaks D1) or making the paper row the case file (loses the workflow already running).
- **The daily run keeps the 30-day floor and covers only entities someone has searched.** New filings are recent by definition, a daily all-years sweep would re-buy every page every day, and legal entities created only for contracts would otherwise be searched (and billed) without anyone asking. A person's "Confirm names and search courts" / "Search again" is always all years. Rejected: an all-years sweep every day.
- **Thresholds apply to scoring from now on**; pending cases are re-scored when a search sees them again, and nothing is confirmed retroactively by a settings change (no surprise spend). Rejected: re-classing and auto-confirming every pending case on save.
- **Auto-confirmations never feed the history signals** (`confirmed_before` / `rejected_before` read person labels only), so the scorer cannot reinforce its own guesses.
- **"Paper notice" is a non-blocking step** (done when attached, otherwise skipped "Not received yet"); the design's "Category" step is the existing Check details step, which blocks with "no category set" when the AI could not pick one. Rejected: a blocking paper step (a court-found case may never get paper and option C has no skip) and a new category step key.
- **Confirmed cases lists every notice** (case files and plain letters), so a closed letter is still findable after the register goes; letters show "Registered from upload" in the Confirmed column. Rejected: keeping `/notices/register` beside it (two overlapping lists).
- **One audit row per discovery run**, not per candidate: each `write_audit_log` holds the app-wide advisory lock until commit; the candidate rows themselves carry evidence, aliases and `retrieved_at`. Decisions (confirm, reject, thresholds) are audited one by one.
- **The Active workflows list computes each tracker on read** (ponytail, capped at 500 open notices); storing the current step would duplicate the option-C read model.

### A3.17 Risks

- **Unverified provider behaviour (live-key):** the `page` request parameter, `sortBy`, the four search-row fields, the vendor's history depth and its status words. The loop guard stops paging when a page repeats, missing fields show "Unavailable", and the first real search (by the user) is the check; record the findings in `ecourts.py`.
- **Cost of auto-confirm (D4, no cap):** each active auto-confirmed case costs ₹1.50 once, then monitoring (₹0.15–1.65 a day) and the existing automatic download of *new* orders (₹5.25 each). Budget alerts are the only brake by decision. The validation table and a high default (0.85) are the guard against confirming noise.
- **Very large entities:** more than about 900 pages in one run reaches the 720 s soft limit; the run fails plainly with everything found so far kept and identification jobs already queued; "Search again" re-searches from page 1 (ponytail: per-name runs if this happens).
- **Concurrency:** a paper notice matching a case at the same moment a confirmation opens its case file hits the unique index; the losing side rolls back and attaches on retry (next tick or the job). Covered by a test.
- **Behaviour change:** entities nobody has searched are no longer searched daily; the Entities page shows them as not monitored.
- **Mocks:** the mock category agent returns null, so mocked case files land in Check details; tests that need routing patch `identify.pick_category*`.
- **D7 deletes dev data irreversibly** (audit log and spend ledger kept); the orchestrator shows the dry run to the user before `--apply`.


**A3 orchestrator note (2026-12-01, found while A3 was being written):** no notice category is ever saved — `admin.list_categories` calls `ensure_default_categories`, which only flushes, and the GET route never commits, so the dev DB has 0 categories and every pick points at a row that does not exist. The `case_category_agent` (D6) needs saved active categories, so **T076 also fixes this** (persist the defaults once per org, committed; reading the list must not create fresh ids each time) with a test. The category agent's input also gets the case's acts and sections when the record has them (T070), since acts like the Negotiable Instruments Act s.138 decide "Cheque dishonour".

## Open questions

- **Q2 — RESOLVED 2026-12-01: (C) the notice tracks its own steps** (user decision). Original question (Addendum A2.3): how should a notice ride the Workflows builder?** (A) a hidden intake
  request per notice, engine unchanged (leaks into ~28 intake queries); (B) attach engine runs to notices
  (changes the 2,608-line engine and needs a notice approval subject); (C) **recommended** — notice
  workflows are edited in the builder, the notice pins the steps and its tracker is worked out from the
  notice's own facts; approvals are recorded decisions by a team member or lead and do not appear on the
  Approvals page. T053 and T057 are written for (C) and wait for this answer; nothing else does.

- **Q1 — RESOLVED 2026-11-30: (a) retire `create_notice`** (user decision). Original question: Ask Aegis `create_notice` tool. The chat assistant today can log a notice
  with no document. In the new design a notice is registered by upload, mailbox,
  discovery or the outgoing form, and is then read, checked and routed. Options:
  (a) retire `create_notice` and keep `list_notices`, `read_notice`,
  `draft_notice_response` pointed at the new service; (b) keep it as "record an
  outgoing notice" (needs entity + category from the chat); (c) keep it as a received
  notice with no file (lands in Needs review). **Recommendation: (a)** — the plan is
  written for (a); (b) can be added later without schema change.

---

# Addendum A4 — "Desk" redesign of the Notices screens (frontend only)

Status: APPROVED   <!-- user, 2026-12-02: "Build C · Desk" -->

Source: the user's 5-phase brief (Pinterest-inspired), Phase 1 in `docs/notice-redesign-v4/understanding.md`,
directions on https://claude.ai/artifact/3BHiCcXw1jMbXUdJGy1M1q (C · Desk chosen). **No backend, schema or API
change.** Every action, permission (`allowed_actions`, `workflow.now.can_act`, `viewer.*`), paid-action confirm,
"Unavailable" date and A/B/C split stays exactly as today. Theme: existing tokens only (`slate-*`, `brand-*`,
semantic `*-subtle`, `us`), no `bg-white`, no new fonts or colours; primitives from `@/components/ui` only.

## A4.1 Navigation (replaces the numbered 5-step nav the user disliked)
Two spaces, never numbered, no chevrons:
- **Cases**: `My desk` (`/notices/desk`, new) · `All cases` (`/notices/cases`).
- **Monitoring** (only when `viewer.can_see_all`): `Entities` (`/notices/entities`) · `Found cases`
  (`/notices/discovery`) · `Review queue` (`/notices/review`, count `summary.tabs.review`).
Header = title, a two-option space switch (Cases | Monitoring with the review count), the sub-tabs of the active
space, the two create buttons (unchanged modals). Frozen contract:
```ts
// notices/_nav.tsx
export type NoticesNavTab = "desk" | "cases" | "entities" | "discovery" | "review";
// notices/_header.tsx — signature unchanged: NoticesHeader({ active }: { active: NoticesNavTab })
```
`/notices/workflows` becomes a redirect to `/notices/desk` (old links, notifications). `/notices` lands on
`/notices/entities` only for a can-see-all viewer with no monitored entity, else `/notices/desk`.

## A4.2 My desk (`/notices/desk`)
Split view: list left (~560px), preview right; stacks on narrow screens.
- Tiles (server counts, they filter the list): Waiting on you = `workflows.counts.mine`; Hearings this month =
  `summary.hearings_this_month` (opens All cases); Need an owner = `summary.unassigned`.
- View chips: My desk · Blocked (`blocked_only`) · All cases · Filed against us · Filed by us · Decided
  (the last four link to `/notices/cases` with its existing params). No client-invented filters.
- Groups from `noticesApi.workflows`: **Waiting on you** (`scope=mine`), **Waiting on your team**
  (`scope=team` minus mine), **Needs an owner** (`scope=all`, rows whose current step is the Assign step — check
  how `boards.py` marks it; can-see-all viewers only). Row: raised-by chip, court, title, next action
  (`needed ?? step_name`), due (`dueText`), who / blocked. Pure grouping function + test.
- "Coming up": next 8 days of `due_at` and `next_hearing_date` from the loaded rows.
- Preview of the selected row (`noticesApi.get`): header, `CaseTracker` (the next-step banner, acting in place;
  page-only actions navigate to the case with the right `?tab=`), `KeyDatesTable`, paper/order counts, Open case.
Frozen imports from the case file (A4.3 keeps them): `CaseTracker` (`[id]/_case-tracker.tsx`, props unchanged)
and `KeyDatesTable({ dates })` (`[id]/_case-overview.tsx`).

## A4.3 Case file (`/notices/[id]`)
- Breadcrumb "My desk". Header: chips, title, case sentence; actions = Ask Legal (opens the Legal help tab, inline,
  never a popup), Draft reply (if allowed), one **More** menu for the rest of `allowed_actions` (record response,
  reassign, escalate, mark sent, not ours, move to intake, close, legal hold, acknowledge).
- `CaseTracker` restyled into one **next-step banner**: thin segmented stepper with short labels, "Next · step n of
  m · who", needed / pending / blocked in one line, the same buttons and approve / send-back logic, the same
  "Add starter workflows" empty state, "Open in Workflows" for admins.
- Tabs `summary · papers · court · activity · legal`; old `?tab=` values map overview→summary,
  document→papers, requests→legal; `?edit=1` works with papers.
- Summary: papers gallery (A paper notices, B the court record → Court tab, C orders → Papers tab with the
  existing paid confirm), What Aegis read (view mode; "Correct details" → papers&edit=1), Key dates; right rail:
  Deadlines, Owner, court record status (`CourtSummaryCard`), Legal help (count + Ask Legal).
- Papers: gallery strip picks the document (A docs and C orders), viewer + file facts + document date, the reading
  panel beside it (check mode when `edit=1`).
- Court = `CourtPanel`; Activity = `Timeline`; Legal help = `LegalRequestsTab`.

## A4.4 Monitoring
Same pages, new header ids. Review queue: queue list on the left (from the query it already makes, click to
open), the case in the middle with the threshold band, the court record beside, a decision bar; keys C = it is
ours, N = not ours, J / K = next / previous, ignored while typing in a field. Paper notices to match stays.

## A4.5 Path ownership
| Task | Agent | Files |
|---|---|---|
| T090 | frontend-dev | `notices/_nav.tsx`, `_header.tsx`, `page.tsx`, `_links.ts`, `shared.ts`, `desk/**` (new), `cases/**`, `workflows/**` (+ their tests) |
| T091 | frontend-dev | `notices/[id]/**` (+ tests) |
| T092 | frontend-dev | `notices/entities/**`, `discovery/**`, `review/**` (+ tests) |
| T093 | orchestrator | typecheck, vitest, browser check |

## A4.6 As built (2026-12-02)
- After the first build the user said the card list "is not suitable for the bulk view" (82 open, 197 decided, 130 to
  review). Changed: My desk and All cases are one dense table (one line per case, sortable Case / Due / Next hearing,
  group rows for Waiting on you / your team / Needs an owner); a clicked row opens the case in a side panel beside the
  table (closable, not a popup), and the table drops court / with / paper / orders while it is open. All cases shows
  50 a page. The review queue opens as a table of every waiting case (score, case, matched name, court, filed, why
  unsure; sortable by score and filed); a row opens the decide view with C / N / J / K.
- "Needs an owner" is claimed before "Waiting on your team" (an admin's team scope holds every case). Due text counts
  calendar days (due at 18:00 today read "tomorrow" before). Past "next hearings" read "· passed". The summary shows
  three court orders and three hearings, with the rest under Papers / Court. Coming up shows three events a day + count.
- Duplicate "My desk" / "All cases" chips removed (they are the sub-tabs). No backend change.

---

# Addendum A5 — Notices for the legal team: hearing cycle, notice workflows and decisions, a view for each role

Status: APPROVED   <!-- user, 2026-12-02: "Approve A5"; T121/T122 split into T125/T126 at /tasks (ownership only) -->

Source: `docs/notice-redesign-v4/rethink-by-role.md`. It holds the people, their questions and the model, plus the
user's decisions of 2026-12-02. Background data and research are in `docs/notice-redesign-v4/workflow-proposal.md`.
**No spec amendment, by the user's choice**, so this addendum is the source of truth for A5. It changes backend
logic, adds three migrations and extends the API.

These stay as they are:
- monitoring: entities, found cases, the review queue;
- paper notices, reading, deadlines and reminders;
- routing, acknowledge and escalation;
- Ask Legal;
- every paid-action confirm and the "Unavailable" wording.

## A5.0 Decisions this plan builds on
| # | Decision (user, 2026-12-02) |
|---|---|
| D1 | Each case has a **department** (the intake form's list). Aegis suggests it and a person confirms. |
| D2 | **Stale** = no hearing or order for 12 months. |
| D3 | The 11-step line is replaced: a **short intake** plus **notice workflows that start on events** (named "Notice workflows" in the app — never "playbooks", which already means contract-review playbooks, `/playbooks`). |
| D4 | Court changes (orders, status, stage) are **marked reviewed**. |
| D5 | **No money tracking**: no amounts, no provisions, no exposure. A **risk rating** (high / medium / low) ranks cases and decides approvals. |
| D6 | The **case owner records hearing outcomes**. Court data pre-fills the next date. A login for external counsel comes later. |
| D7 | A recorded **decision with a deadline** for: appeal or accept a ruling · reply to a legal notice · settlement offers · a new case against us (engage counsel, approve the strategy). |
| D8 | Executives get a **portfolio screen, a weekly email digest, a quarterly report (PDF / Excel) and a business-head view**. |
| D9 | The first screen shows **hearings and recent rulings / changes**, with side counts by department, period and type (ongoing, decided, stale). |

## A5.1 The model in one picture
```
CASE FILE   department · risk · our counsel · business contact · court status (worked out) · last outcome
   │
HEARINGS    one row per hearing date from link onward: listed (court / person) → outcome recorded by the owner
   │
EVENTS      case opened · hearing coming up · order gives a direction · ruling against us · settlement offer
   │
WORKFLOWS   notice workflows (Admin → Workflows): "when <event> on <who raised / category / department / risk>,
   │        run these steps" — tasks, decisions (a choice) and approvals (by risk), each with a due date
   │
RUNS        one run per event per case; the "case opened" run is today's notice workflow, shortened
```
Screens:
- **My week**: counsel and paralegals.
- **All cases**: bulk work.
- **Fix list**: data hygiene.
- **Portfolio**: Head of Legal.
- **My department**: business heads.

Outputs: a weekly digest and a quarterly report.

## A5.2 Phases (each phase ships on its own and is usable)
| Phase | Delivers | Migration |
|---|---|---|
| **P1 Case basics + hearing cycle** | court status · department · risk · our counsel · business contact · hearings and outcomes · court updates review · My week · All cases (filters, bulk) · Fix list · case file | `0090_notice_hearings` |
| **P2 Notice workflows + decisions** | event triggers · runs · decisions with choices · approvals by risk · due dates relative to the event · settlement offer · builder changes · actions on My week and the case file | `0091_notice_triggers` |
| **P3 Executives** | Portfolio · My department (department viewers) · weekly digest · quarterly report (Excel + print-to-PDF page) | `0092_notice_dept_viewers` |

The migrations run one after another (single head). A phase's contracts below are frozen before its first wave.

---

## P1 — Case basics and the hearing cycle

### A5.3 Court status — `app/notices/case_status.py` (new)
Worked out from the court record, never stored. One SQL expression serves the row value, the filters and the counts,
so they cannot disagree. `today = local_today()` is the date in `settings.intake_business_timezone`. That setting
defaults to UTC; India must set `Asia/Kolkata`, or a hearing at 9 am reads as "yesterday" before 05:30 IST.

"Last move" is the latest of:
- `court_case.last_hearing_date`;
- the newest `court_case_order.order_date`;
- `court_case.filing_date`;
- the newest recorded `notice_hearing.hearing_date` that has an outcome.

Rules, first match wins:

| Value | Rule | Label |
|---|---|---|
| `closed` | `notice.status = 'closed'` | Closed / Decided |
| `pre_court` | open, no `court_case_id` | Notice stage |
| `decided_to_close` | open, and any of: `disposed_on` set · `decision_date` set · court status word in `DECIDED_WORDS` · latest outcome `decided` | Decided — to close |
| `hearing_scheduled` | `next_hearing_date >= today` | Hearing scheduled |
| `awaiting_update` | `next_hearing_date` in `[today-30, today-1]` | Waiting for court update |
| `no_date` | last move `>= today-365` | No date, active |
| `stale` | otherwise | Stale |

```python
STALE_DAYS = 365; AWAITING_DAYS = 30
DECIDED_WORDS = {"DISPOSED", "DECIDED", "DISMISSED", "DISMISSED_IN_DEFAULT", "WITHDRAWN"}   # identify.is_decided uses it
CourtStatusLit = Literal["hearing_scheduled", "awaiting_update", "no_date", "stale", "decided_to_close", "pre_court", "closed"]
PeriodLit = Literal["30d", "90d", "1y", "all"]
def local_today() -> date
def status_expr(today: date)          # the only implementation
def last_move_expr()
def decided_on_expr()                 # coalesce(decision_date, disposed_on, closed_at::date) — court date first
def filed_on_expr()                   # coalesce(filing_date, received_on, notice_date, created_at::date)
def court_data_stale_expr()           # court_case.sync_state IN COURT_STALE_STATES (constant moves here from service.py;
                                      # service.py imports it, so case_status never imports service)
def period_start(p: PeriodLit, today: date) -> date | None
```
A period counts court dates, never Aegis dates. All 279 dev case files were opened in December 2026, so counting by
Aegis date would make every number 279. The status shows whatever the intake progress is, and `court_data_stale`
sits beside it.

### A5.4 Case basics — `notices/service.py`, `notices/departments.py` (new), `court/identify.py`, `court/identification.py`
- **Department (D1).**
  - `department_options()` returns the options of the intake form's `department` question (`intake/agreement_forms.json` via `form_fields`).
  - The existing category agent returns `department` in the same call. `CaseCategoryOutput` gains `department: str | None` and the prompt lists the departments; bump the prompt version.
  - The agent's answer is stored with `department_source='ai'` only when the case has no department or an AI one.
  - A person sets it through `PATCH` (`department_source='user'`).
  - Timeline events: `department_suggested` (with the reason) and `department_set`.
  - Existing cases stay blank; there is no paid backfill. Bulk set (A5.8) covers them.
- **Risk (D5):** `high | medium | low | null`, set by a person (PATCH or bulk). Aegis does not guess it. It feeds
  approvals (P2), the portfolio and the digest.
- **Our counsel:** free text (≤ 300 chars). The case file suggests the names in `court_case.advocates`, which 81 of 82
  dev cases have.
- **Business contact:** a user in the org. They see the case read-only (P3), and a notice workflow step can be assigned to
  them (P2).
- `PATCH /notices/{id}` gains `department`, `risk`, `our_counsel` and `business_contact_user_id`:
  - It is allowed when `edit` is in `allowed_actions`.
  - A department outside the list, or a user from another org, is a 422.
  - It writes an audit row and a timeline event like the other patched fields.

### A5.5 Hearings and outcomes (D6) — `notices/hearings.py` (new), hooks in `court/sync.py`, `court/identification.py`
`notice_hearing` has one row per (notice, date), tracked **from the day the case file is opened**. Old hearings in
`court_case.record.hearings` are shown as history and never turned into rows (a dev case has 92).

Upkeep: `hearings.sync_from_case(db, case)`, called at the end of `apply_case_record`, which also runs for the
baseline link (`baseline=True`). `identification` calls it only if a confirmation path writes the first record
without `apply_case_record` (T102 checks which):
- **On link:** if `next_hearing_date >= today`, a row is added (`source='court'`, purpose from the record's hearing
  entry for that date, else `court_case.stage`). A next date that has already passed adds no row: the court status
  already says "waiting / stale".
- **The court moves a future date (D_old > today → D_new):** the D_old row gets `outcome='moved'`, `next_date=D_new`,
  `recorded_by=null` (the court did it), and a D_new row is added. A moved hearing cancels its "hearing coming up"
  run (P2).
- **The court gives a new date after D_old has passed:** only the D_new row is added. D_old stays "outcome to
  record", and its form pre-fills `next_date = D_new` and the court's purpose / business text for D_old when the
  record has them.
- **A person adds a hearing** (a paper notice, or a date the court data doesn't have yet): `source='person'`. If the
  court later gives the same date, that is the same row (unique per notice and date).

Outcome (owner, or `notice:update`):

| `outcome` | `result` (only for order_passed / decided) | effect |
|---|---|---|
| `adjourned` · `part_heard` · `reserved` · `not_reached` · `other` | — | `next_date` creates the next row |
| `order_passed` · `decided` | `in_favour` · `against` · `partly` · `neutral` | `against` / `partly` fire **ruling against us** (P2); `decided` makes the status `decided_to_close` |

**Outcome to record** means: `hearing_date < today`, no outcome, the case is open. Recording an outcome writes an
audit row (`notice.hearing_outcome_recorded`) and a timeline event. It can be corrected by the same person or by
`notice:update`, and a correction is audited again.

### A5.6 Court updates review (D4) — `notices/service.py`
- An update is a `court_case_change` with `alert_kind IN ('order','status','stage')` on the case. Hearing-date
  changes are handled by A5.5, so they are not reviewed twice.
- Updates stay "to review" until marked: `POST /notices/{id}/court-updates/review` with `{change_ids | null, note}`.
  - It is open to the owner or `notice:update`.
  - It is idempotent; an id not on this case is a 404.
  - It writes an audit row and a timeline event.
- Closing a case marks its remaining updates reviewed.
- Every update carries `can_review` for the viewer, so no button can 403.
- On day one nothing would show, because a baseline link writes no change rows. So orders and decisions **dated** in
  the last 14 days that have no change row are listed as `source='record'` ("On file", never to review).

### A5.7 The "case opened" workflow, shortened (D3, intake part) — `workflows/builtin.py`, `notices/workflow.py`, `workflows/service.py`
- **Starters:**
  - Filed against us = Received · AI reads · Check details · Assign · Acknowledge · Paper notice · Decide response
    (`paper_only`, P2 adds the choice) · Approve response (`paper_only`) · File / send reply.
  - Filed by us = Recorded · AI reads · Check details · Assign · Acknowledge · Prepare notice (`paper_only`) ·
    Approve notice (`paper_only`) · Send notice · Their reply.
- **`hearings` and `close` steps leave the starters.** Hearings become A5.5, and close is the existing action. Both
  keys stay valid for an org's own workflows.
- **"Has paper"** = an `original` document, or `direction='sent'`, or a live `notice`-kind deadline.
  - A `paper_only` task or approval with no paper is `skipped` ("No paper notice to answer").
  - `response_recorded` with no paper is skipped the same way. Today it waits forever.
- `view()` gains `in_court: bool` (steps exist and there is no current step).
- `_clean_notice_steps` accepts `config.paper_only` (bool) on tasks and approvals.
- **Migration 0090 rewrites enabled notice workflows and completed pins:**
  - drop `hearings` / `close` system steps;
  - set `paper_only` on the tasks and approvals that sit **between Acknowledge and the first reply / send step**, by
    position, because an admin may have renamed them.

### A5.8 Screens (P1)
Nav, Cases space: **My week** (`/notices/desk`, id `desk` kept) · **All cases** · **Fix list** (`/notices/fix`,
can-see-all only). Monitoring is unchanged. Landing is unchanged (A4); P3 adds the role landing.

**My week (D9)**
- Scope switch: Mine · My team · All (the last only for can-see-all). It is kept in the URL.
- Left column:
  1. **Diary**: overdue deadlines, then today, tomorrow, this week and next week. Each line shows the hearing or
     deadline, case, court, case no., stage / purpose, owner, risk, last outcome, and a dot when the court data is
     out of date.
  2. **Outcomes to record**: one line per hearing. "Record" opens the outcome form in the side panel (not a popup)
     with the next date pre-filled.
  3. **Recent rulings and court changes (14 days)**: decided / order / status / stage items with Review. "On file"
     items carry no button.
  4. P2 adds **Actions and decisions due**.
- Right rail (sticky; below the tables under `lg`):
  - period (30d · 90d · 1y · All);
  - type: ongoing (scheduled / waiting / no date), stale, decided to close, decided in the period;
  - department;
  - risk;
  - side;
  - court-data freshness ("checked <time>" / "sync is off" / "n cases out of date").
  - Every count links to All cases with that filter.

**All cases**
- A dense table: case · status · risk · department · court · stage · next hearing · last outcome · owner · counsel ·
  to review. 50 a page; the side panel opens on click.
- Search (`q`), with filters for status, department, risk, court, age, side, mine, team, waiting on me, blocked,
  no owner, outcome missing, to review, period (history). All filters are in the URL and shown as removable chips.
- Bulk bar on row checkboxes: set department · set risk · assign owner · mark updates reviewed. It reports
  "n done, m not changed: reason" inline.
- The A4 chips and groups map to these filters, so nothing from the desk is lost.

**Fix list**
- Counted sections, each with a table and the bulk bar: outcomes missing · no owner · no department · no risk ·
  no counsel · orders not downloaded (existing paid confirm) · court data out of date · found cases to review (link).

**Case file**
- Header: status chip and stale-data note; editable risk, department ("Suggested by Aegis" under an AI value),
  counsel (with suggestions) and business contact, when `edit` is allowed.
- Summary: **Hearings** card (next hearing; past hearings since opening with outcomes; "Record outcome"; "Add
  hearing"; the record's older hearings collapsed) · **Court updates** card · existing panels.
- `CaseTracker` shows the opened run. With `in_court` it collapses to "Intake done · <status>".

### A5.9 API (P1)
| Method | Path | Request | Response | Auth |
|---|---|---|---|---|
| GET | `/notices/week` | `WeekParams` | `NoticeWeek` | A (+ `_NOTICES_VIEW`) |
| GET | `/notices/cases` | `CaseListParams` (extended) | `CaseListResponse` (extended) | A |
| GET | `/notices/fix` | — | `FixList` | R (can-see-all) |
| GET | `/notices/departments` | — | `list[str]` | A |
| GET | `/notices/{id}/hearings` | — | `HearingList` | A |
| POST | `/notices/{id}/hearings` | `HearingCreate` | `HearingList` | A + `edit` |
| POST | `/notices/{id}/hearings/{hid}/outcome` | `OutcomeRequest` | `HearingList` | A + owner or U |
| POST | `/notices/{id}/court-updates/review` | `ReviewUpdatesRequest` | `NoticeDetail` | A + owner or U |
| POST | `/notices/bulk` | `BulkRequest` | `BulkResult` | A; checked per notice |
| PATCH | `/notices/{id}` | `NoticePatch` (extended) | `NoticeDetail` | existing |

The new GET routes are declared before `/{notice_id}` in `routes.py` (path order).
`NoticeSummary.hearings_this_month` uses the same hearing source as the diary: `court_case.next_hearing_date` plus
hearing deadlines on cases with no court record. Dev has 14 future hearings and 0 hearing deadlines.

### A5.10 Pydantic (P1, frozen; `notices/schemas.py`)
```python
RiskLit = Literal["high", "medium", "low"]
OutcomeLit = Literal["adjourned", "part_heard", "reserved", "not_reached", "order_passed", "decided", "moved", "other"]
ResultLit = Literal["in_favour", "against", "partly", "neutral"]
ScopeLit = Literal["mine", "team", "all"]

class WeekParams(BaseModel):
    scope: ScopeLit = "mine"; period: PeriodLit = "90d"

class DiaryItem(_Out):
    notice_id: str; title: str; date: date; kind: Literal["hearing", "deadline"]
    hearing_id: str | None; deadline_label: str | None; overdue: bool
    court_name: str | None; case_number: str | None; stage: str | None; purpose: str | None
    owner: NamedRef | None; risk: RiskLit | None; department: str | None
    last_outcome: OutcomeLit | None; court_status: CourtStatusLit; court_data_stale: bool

class OutcomeDue(_Out):
    notice_id: str; hearing_id: str; title: str; hearing_date: date
    court_name: str | None; purpose: str | None; owner: NamedRef | None
    suggested_next_date: date | None; court_business: str | None    # pre-fill from the court record
    can_record: bool

class CourtUpdate(_Out):
    id: str; notice_id: str; title: str; kind: Literal["order", "status", "stage", "decided"]
    field: str; old_value: Any; new_value: Any; at: datetime
    source: Literal["change", "record"]; can_review: bool
    reviewed_at: datetime | None; reviewed_by: NamedRef | None; review_note: str | None

class CountRow(_Out):
    key: str | None; label: str; count: int

class WeekMetrics(_Out):                       # over the scope's cases
    status: dict[CourtStatusLit, int]          # open now; "closed" = decided inside the period (decided_on_expr)
    department: list[CountRow]; risk: list[CountRow]; side: dict[RaisedByLit, int]
    period: dict[Literal["new", "heard", "rulings", "decided"], int]   # filed_on / last_hearing / outcomes with a result / decided_on

class CourtData(_Out):
    sync_on: bool; last_checked_at: datetime | None; stale_cases: int

class NoticeWeek(_Out):
    today: date; scope: ScopeLit; period: PeriodLit
    diary: list[DiaryItem]; diary_total: int               # overdue + today .. today+13, max 200
    outcomes_due: list[OutcomeDue]; outcomes_due_total: int # max 100, oldest first
    recent: list[CourtUpdate]; recent_total: int           # last 14 days, newest first, max 50
    metrics: WeekMetrics; court_data: CourtData

class CaseListParams(BaseModel):              # existing fields kept
    state: Literal["active", "history"] = "active"
    legal_entity_id: str | None = None; raised_by: RaisedByLit | None = None
    court_status: CourtStatusLit | None = None
    department: str | None = None              # "none" = not set
    risk: Literal["high", "medium", "low", "none"] | None = None
    court: str | None = None
    age: Literal["lt1", "1to2", "2to5", "5plus", "unknown"] | None = None
    period: PeriodLit = "all"                  # history: decided inside it
    mine: bool = False; team: bool = False; waiting_on_me: bool = False; blocked: bool = False
    no_owner: bool = False; no_counsel: bool = False; outcome_missing: bool = False; to_review: bool = False
    q: str | None = Field(None, max_length=100)
    sort: Literal["hearing", "last_move", "title", "filed", "decided", "risk"] = "hearing"
    desc: bool = False
    page: int = Field(1, ge=1); page_size: int = Field(50, ge=1, le=100)

class CaseRow(_Out):                           # existing fields kept, plus
    court_status: CourtStatusLit; court_data_stale: bool; stage: str | None; last_move: date | None
    decided_on: date | None; department: str | None; risk: RiskLit | None; our_counsel: str | None
    owner: NamedRef | None; last_outcome: OutcomeLit | None; outcomes_due: int; to_review: int

class FixSection(_Out):
    key: Literal["outcome_missing", "no_owner", "no_department", "no_risk", "no_counsel", "orders_not_downloaded",
                 "court_stale", "found_to_review"]
    count: int
class FixList(_Out):
    sections: list[FixSection]                 # the tables come from /notices/cases with the matching filter

class Hearing(_Out):
    id: str; hearing_date: date; source: Literal["court", "person"]; purpose: str | None
    outcome: OutcomeLit | None; result: ResultLit | None; next_date: date | None; note: str | None
    recorded_by: NamedRef | None; recorded_at: datetime | None; outcome_due: bool
class HearingList(_Out):
    upcoming: list[Hearing]; past: list[Hearing]     # tracked rows
    record_history: list[dict]                        # court_case.record.hearings, newest first, read-only
    can_record: bool; can_add: bool

class HearingCreate(BaseModel):
    hearing_date: date; purpose: str | None = Field(None, max_length=300)
class OutcomeRequest(BaseModel):
    outcome: Literal["adjourned", "part_heard", "reserved", "not_reached", "order_passed", "decided", "other"]
    result: ResultLit | None = None            # required for order_passed / decided, else 422
    next_date: date | None = None              # must be after hearing_date
    note: str | None = Field(None, max_length=2000)

class ReviewUpdatesRequest(BaseModel):
    change_ids: list[str] | None = Field(None, max_length=200); note: str | None = Field(None, max_length=1000)

class BulkRequest(BaseModel):
    notice_ids: list[str] = Field(min_length=1, max_length=100)
    action: Literal["set_department", "set_risk", "reassign", "review_updates"]
    department: str | None = None; risk: RiskLit | None = None
    owner_user_id: str | None = None; team_id: str | None = None; note: str | None = Field(None, max_length=1000)
class BulkFailure(_Out):
    notice_id: str; reason: str
class BulkResult(_Out):
    done: list[str]; failed: list[BulkFailure]

# NoticePatch += department: str | None; risk: RiskLit | None; our_counsel: str | None (≤300); business_contact_user_id: str | None
# NoticeDetail += court_status, court_data_stale, department, department_source: Literal["ai","user"] | None, risk,
#                 our_counsel, counsel_suggestions: list[str], business_contact: NamedRef | None,
#                 next_hearing: Hearing | None, outcomes_due: int, court_updates: list[CourtUpdate], to_review: int
# NoticeWorkflowView += in_court: bool;  ActionLit += "review_updates", "record_outcome", "add_hearing"
```
`waiting_on_me` and `blocked` take their ids from the workflow board's scan (`boards.workflows`, capped at 500,
already marked with a ponytail comment). Each bulk item goes through the single-action service method, in its own
transaction, so one refusal never undoes the others.

### A5.11 TypeScript (P1, frozen; `lib/types.ts` + `endpoints.ts`): copy A5.10 exactly
```ts
export type NoticeRisk = "high" | "medium" | "low";
export type HearingOutcome = "adjourned" | "part_heard" | "reserved" | "not_reached" | "order_passed" | "decided" | "moved" | "other";
export type RulingResult = "in_favour" | "against" | "partly" | "neutral";
export type NoticePeriod = "30d" | "90d" | "1y" | "all";
export type CourtStatus = "hearing_scheduled" | "awaiting_update" | "no_date" | "stale" | "decided_to_close" | "pre_court" | "closed";
export type NoticeScope = "mine" | "team" | "all";
// + DiaryItem, OutcomeDue, CourtUpdate, CountRow, WeekMetrics, CourtData, NoticeWeek, FixSection, FixList, Hearing,
//   HearingList, HearingCreate, OutcomeRequest, ReviewUpdatesRequest, BulkRequest, BulkResult — field for field as A5.10
//   (date → string, datetime → string, dict → Record, Any → unknown)
// CaseListParams / CaseRow / NoticePatch / NoticeDetail / NoticeWorkflowView / NoticeAction extended as A5.10
// noticesApi += week(p), fix(), departments(), hearings(id), addHearing(id, b), recordOutcome(id, hid, b),
//               reviewUpdates(id, b), bulk(b)
```

---

## P2 — Notice workflows and decisions (D3, D7)

### A5.12 Notice workflows that start on events
A notice workflow gains a **trigger** (the builder's "When"). In the app these are "Notice workflows", never
"playbooks": that word already names the contract-review playbooks (`/playbooks`, `app/playbooks/`). It is stored as today's `workflow` row and edited in Admin →
Workflows, with the same teams, SLAs and approvals.
- `criteria.trigger` is one of `opened` (default, today's workflows) · `hearing_upcoming` · `order_direction` ·
  `ruling_against` · `settlement_offer`.
- `criteria.trigger_days`: 1–30, for `hearing_upcoming` only, default 7.
- `criteria.conditions` adds `department` and `risk` (op is / is_not) to `category`. `used_for` (who raised it)
  stays as it is.
- `select_notice_flow(..., trigger, department, risk)` keeps today's precedence (a who-raised match beats either,
  then more conditions, then `eval_order`). The precedence is applied among the workflows with that trigger.

**Steps:**
- System steps (`ai_task` + `notice_step`) only when the trigger is `opened`.
- **Task** (`human_task`). `config.options` (2–6 short strings) makes it a **decision**: completing it needs a
  `choice`.
- **Approval.** `config.when_risk` (subset of high / medium / low; empty = always) skips it otherwise. **A case with
  no risk set never skips** (fail safe: an unrated case is approved, not waved through). The approver is the team
  lead, as today, or a specific person.
- `config.assign_by` gains "The business contact".
- **Due date.** `config.due_days` (−60…365) counts from the run's anchor date: the hearing date, the deadline, the
  ruling date or the offer date. Negative means before. It falls back to `sla_hours` after the previous step (today's
  rule).
- `paper_only` stays an `opened`-only flag.

### A5.13 Runs — `notices/triggers.py` (new), `notices/workflow.py`
- The `opened` run stays where it is (`notice.workflow_*` pin, today's tracker). There is no data move.
- Every other event creates a `notice_run`:
  - fields: notice, workflow, trigger, `trigger_ref` (hearing id / deadline id / hearing id of the ruling / event id),
    `anchor_date`, pinned `steps`, `status` open | done | cancelled;
  - unique on (notice, trigger, trigger_ref), so an event fires once;
  - with no matching notice workflow, nothing is created and nothing is pretended.
- The tracker's step logic is reused for runs: `view_run(run)`, with step events carrying `run_id`. Send-back goes
  to the previous task in the same run.
- A run is done when every step is done or skipped. It is cancelled when the notice closes, and a
  `hearing_upcoming` run is cancelled when its hearing is moved. A cancelled run keeps its history.
- The choice and the approval sit in the timeline (`decision_recorded`, `step_completed`) and in the case file's
  **Decisions** list.

**Firing:**

| Trigger | Where | Anchor |
|---|---|---|
| `hearing_upcoming` | beat `notice-workflow-tick` daily 07:40 UTC (`app.jobs.tasks.notice_workflow_tick`): open cases with a tracked hearing in `[today, today+trigger_days]` and no run for it yet (catch-up safe) | hearing date |
| `order_direction` | `deadlines.create_order_deadline` after the row is written | deadline due date |
| `ruling_against` | `hearings.record_outcome` with result `against` / `partly` | hearing date |
| `settlement_offer` | `POST /notices/{id}/settlement-offer` (owner or U): event + run | offer date |

The tick commits before any dispatch and takes a `pg_try_advisory_xact_lock` in its own key space (the
extraction-sweep pattern). It makes no AI calls.

### A5.14 Starter notice workflows (`workflows/builtin.py`, added by "Seed defaults")
| Name | Trigger · conditions | Steps |
|---|---|---|
| Case opened — filed against us | opened · them | A5.7 steps, with Decide response = options *Reply / Settle / No reply*; then **Engage counsel** (task, due 3 days); **Approve strategy** (approval, when_risk high) |
| Case opened — filed by us | opened · us | A5.7 steps |
| Hearing coming up | hearing_upcoming · 7 days | **Brief counsel and ready the papers** (task, due −3) |
| Order gives a direction | order_direction | **Confirm the deadline and act on the order** (task, due 0) |
| Ruling against us | ruling_against | **Decide: appeal or accept** (options *Appeal / Accept / Seek review*, due 20; the instructions say to check the limitation period for that court); **Approve the decision** (approval, when_risk high, medium) |
| Settlement offer | settlement_offer | **Assess the offer** (options *Accept / Reject / Counter*, due 7); **Approve** (approval, always) |

Due days are starting points the admin edits. Aegis does not work out limitation periods.

### A5.15 API, Pydantic and TypeScript (P2, frozen)
```python
TriggerLit = Literal["opened", "hearing_upcoming", "order_direction", "ruling_against", "settlement_offer"]

class StepCompleteRequest(BaseModel):        # extended
    decision: Literal["done", "approve", "reject"] = "done"
    note: str | None = Field(None, max_length=2000)
    run_id: str | None = None                # None = the opened run
    choice: str | None = Field(None, max_length=40)   # required when the step has options; must be one of them

class RunStep(_Out):                         # = today's NoticeWorkflowStep + these
    options: list[str] | None; choice: str | None
class NoticeRun(_Out):
    id: str; trigger: TriggerLit; workflow_name: str | None; anchor_date: date | None
    label: str                               # "Hearing on 4 Dec", "Order of 2 Dec: file reply", …
    status: Literal["open", "done", "cancelled"]; steps: list[RunStep]; now: NoticeWorkflowNow | None
class ActionItem(_Out):                      # My week "Actions and decisions due"
    notice_id: str; title: str; run_id: str | None; step_id: str; step_name: str
    kind: Literal["task", "decision", "approval"]; due_at: datetime | None; overdue: bool
    trigger: TriggerLit; can_act: bool
class SettlementOfferRequest(BaseModel):
    received_on: date; note: str | None = Field(None, max_length=2000)

# NoticeDetail += runs: list[NoticeRun]      (open first, then the last 20 done / cancelled)
# NoticeWeek   += actions: list[ActionItem]; actions_total: int     (my or my team's current steps, by due date)
# POST /notices/{id}/settlement-offer → NoticeDetail (A + owner or U); audit notice.settlement_offer_recorded
# POST /notices/{id}/steps/{step_id}/complete — body as above; 409 when not current; 422 bad / missing choice
# ActionLit += "record_settlement_offer"
```
The TypeScript mirrors these field for field (`TriggerLit` → `NoticeTrigger`).

**Builder** (`workflow-builder/[id]/_designer.tsx`), for a notice workflow:
- settings: **When** (trigger), "days before" for hearing_upcoming, and the department / risk conditions;
- steps: decision choices, "Due N days before / after <anchor>", "Only for risk …" on approvals, the paper-only
  checkbox (opened only), and "The business contact" as an assignee.

`_clean_notice_steps(raw, trigger)` 422s anything outside these rules.

---

## P3 — Executives (D8)

### A5.16 Portfolio — `/notices/portfolio` (can-see-all), `notices/portfolio.py` (new)
- **Open cases:** a risk × department matrix (counts link to All cases), plus by entity and by court (top 8).
- **High-risk cases:** one line each — title, department, status, next hearing, last outcome, owner.
- **Decisions waiting:** every current decision / approval step, with mine highlighted.
- **Trend, last 8 quarters:** new (`filed_on`) vs decided (`decided_on`), and rulings recorded by result
  (`notice_hearing.result`). Older decided cases count as "result not recorded".
- **Data quality:** the Fix list counts.
- **Period switch:** as on My week.

### A5.17 My department — `/notices/department`, `notice_department_viewer` table, `notices/access.py`
- An admin names department viewers (user + department) in the existing Notices admin section
  (`admin/_notice-routing.tsx` gets a "Department viewers" table).
- `visible_filter` adds: `department IN (the viewer's departments)` OR `business_contact_user_id = me`.
- They are read-only automatically: `can_act` (owner or `notice:update`) is unchanged.
- The page lists their department's open cases (title, status, risk, next hearing, last outcome, owner) and the
  steps assigned to them as business contact.
- Viewers need the `notice:assigned` permission (a role grant, as for any notice user).
- **Role landing:** `/notices` goes to Portfolio for a can-see-all viewer who owns no open case, to My department for
  a department viewer who owns none, and otherwise to My week.

### A5.18 Weekly digest — `notices/digest.py` (new), beat `notice-weekly-digest` Monday 02:00 UTC (07:30 IST)
- One digest per person who has something:
  - their hearings this week;
  - outcomes to record;
  - actions and decisions due;
  - court updates to review.
- Can-see-all users also get: new cases, rulings, high-risk hearings this week, and decisions waiting.
- Delivered with `notify_once(event_type="notice.weekly_digest", key={"week": "YYYY-Www"})`: in-app always, email
  only when `NOTICE_EMAILS_ENABLED` (off in dev).
- Only case titles the person can see; links to My week / Portfolio.
- A 2,000-character body cap with "and n more".
- No AI.

### A5.19 Quarterly report — `notices/reports.py` (new)
- `GET /notices/reports/quarterly?quarter=YYYY-Qn` (R, can-see-all) returns `QuarterlyReport`:
  - counts at quarter end: open by risk × department, by court, by entity;
  - in the quarter: new, decided, rulings by result;
  - high-risk cases with their status, last outcome and next hearing;
  - decisions taken (choice, by whom, when).
- `&format=xlsx` returns the same data as an Excel workbook (`openpyxl`, already a dependency): one sheet per
  section.
- PDF is the page `/notices/portfolio/report?quarter=` with print CSS and a "Print / Save as PDF" button. There is no
  new PDF library.
- Every export writes `write_audit_log(action="notice.report_exported", after={"quarter", "format"})`.

### A5.20 P3 contracts (frozen)
```python
class DeptViewer(_Out):
    id: str; user: NamedRef; department: str
class DeptViewerCreate(BaseModel):
    user_id: str; department: str            # in department_options(), user in org, unique pair → 409
class Portfolio(_Out):
    period: PeriodLit
    matrix: list[dict]                       # [{department: str|None, high: int, medium: int, low: int, none: int}]
    by_entity: list[CountRow]; by_court: list[CountRow]
    high_risk: list[CaseRow]                 # max 50
    decisions: list[ActionItem]              # max 50
    trend: list[dict]                        # [{quarter: "2026-Q4", new: int, decided: int, in_favour: int, against: int, partly: int, neutral: int, not_recorded: int}]
    quality: list[FixSection]
class QuarterlyReport(_Out):
    quarter: str; start: date; end: date
    matrix: list[dict]; by_court: list[CountRow]; by_entity: list[CountRow]
    new: int; decided: int; rulings: dict[ResultLit, int]
    high_risk: list[CaseRow]; decisions: list[dict]   # [{notice_id, title, step, choice, by, at}]
# GET/POST/DELETE /notices/admin/department-viewers (ADM) · GET /notices/portfolio?period= (R) ·
# GET /notices/department (A) → {cases: list[CaseRow], actions: list[ActionItem]} · GET /notices/reports/quarterly (R)
```
The TypeScript mirrors these field for field.

---

## A5.21 Data model
**`0090_notice_hearings`** (down `0089_notice_case_files`)

| Table | Column / index | Type / rule |
|---|---|---|
| `notice` | `department` | `String(60)` null; index `(org_id, department)` |
| `notice` | `department_source` | `String(6)` null, check `ai`/`user` |
| `notice` | `risk` | `String(6)` null, check `high`/`medium`/`low`; index `(org_id, risk)` |
| `notice` | `our_counsel` | `String(300)` null |
| `notice` | `business_contact_user_id` | fk `user.id` null, index |
| `notice_hearing` (new) | `id, org_id, notice_id` (fk RESTRICT), `court_case_id` (fk SET NULL), `hearing_date` Date, `source` (`court`/`person`), `purpose` String(300), `outcome` String(20) (check OutcomeLit), `result` String(10) (check ResultLit; set only with order_passed / decided), `next_date` Date, `note` Text, `recorded_by_user_id`, `recorded_at`, timestamps, actor | unique `(notice_id, hearing_date)`; index `(org_id, hearing_date)`; partial index `(org_id, hearing_date) WHERE outcome IS NULL` |
| `court_case_change` | `reviewed_at`, `reviewed_by_user_id` (fk, index), `review_note` Text | partial index `(court_case_id) WHERE alert_kind IN ('order','status','stage') AND reviewed_at IS NULL` |

- Data: a `notice_hearing` row for each open linked case whose `next_hearing_date >= today` (14 on dev).
- The A5.7 workflow / pin rewrite.
- Downgrade: drop everything above; re-append the `Hearings` / `Close` steps; remove `paper_only`.

**`0091_notice_triggers`** (down `0090_notice_hearings`)
- `notice_run`: `id, org_id, notice_id` (fk RESTRICT), `workflow_id` (fk SET NULL), `workflow_name`, `trigger`
  String(20) (check TriggerLit minus `opened`), `trigger_ref` String(36), `anchor_date` Date, `steps` JSON,
  `status` String(10), `closed_at`, timestamps, actor.
- Indexes: unique `(notice_id, trigger, trigger_ref)`, index `(org_id, status)`.
- Data: `criteria.trigger = "opened"` on existing notice workflows.

**`0092_notice_dept_viewers`** (down `0091_notice_triggers`)
- `notice_department_viewer`: `id, org_id, user_id` (fk CASCADE), `department` String(60), timestamps, actor.
- Unique `(org_id, user_id, department)`.

All new models are registered in `app/models.py` and its `__all__`.

## A5.22 Tasks and ownership
| Task | Phase | Agent | Files | dependsOn |
|---|---|---|---|---|
| T100 | P1 | db-engineer | `notices/models.py`, `notices/court/models.py`, `app/models.py`, `alembic/versions/0090_notice_hearings.py` | — |
| T101 | P1 | backend-dev | `notices/case_status.py` (new), `notices/schemas.py` (all A5.10), `notices/routes.py` (week, cases, fix, departments), `notices/boards.py` (week, cases, fix), `notices/service.py` (`summary` hearing source), `court/identify.py` (`is_decided`); tests `test_notice_court_status.py`, `test_notice_week.py` | T100 |
| T102 | P1 | backend-dev | `notices/hearings.py` (new), `court/sync.py` (hook), `court/identification.py` (link hook), `notices/routes.py` (hearings routes), `notices/workflow.py`, `workflows/builtin.py`, `workflows/service.py` (`_clean_notice_steps`: paper_only); tests `test_notice_hearings.py`, `test_notice_intake_workflow.py` | T101 |
| T103 | P1 | backend-dev | `notices/service.py` (detail, patch, review, bulk, close, allowed_actions), `notices/departments.py` (new), `notices/routes.py` (review, bulk), `court/identify.py` (prompt / result), `court/identification.py` (`_set_category`), `ai/schemas.py`, `ai/prompt_versions.py`, `ai/tool_runtime.py` (`_notice_brief`: case_state, department, risk, next hearing, last outcome); tests `test_notice_case_basics.py`, `test_notice_court_updates.py`, `test_notice_bulk.py` | T102 |
| T104 | P1 | frontend-dev | `lib/types.ts`, `lib/endpoints.ts`, `notices/_nav.tsx`, `notices/_rail.tsx` (new), `notices/desk/**` (My week; the A4 `_groups.ts` and its test go) (+ tests) | — (frozen contract) |
| T105 | P1 | frontend-dev | `notices/cases/**`, `notices/fix/**` (new) (+ tests) | T104 |
| T106 | P1 | frontend-dev | `notices/[id]/**` (+ tests) | T104 |
| T107 | P1 | orchestrator | `make test-db`; ruff, pytest, typecheck, vitest; browser check; repo graph | T100–T106 |
| T110 | P2 | db-engineer | `notices/models.py` (NoticeRun), `app/models.py`, `0091_notice_triggers.py` | T107 |
| T111 | P2 | backend-dev | `notices/triggers.py` (new), `notices/workflow.py` (runs, options, when_risk, due_days, business contact), `workflows/service.py` (trigger, conditions, clean), `workflows/builtin.py` (starters); tests `test_notice_triggers.py` | T110 |
| T112 | P2 | backend-dev | `notices/deadlines.py` (order hook), `notices/hearings.py` (ruling hook), `jobs/tasks.py` + `jobs/celery_app.py` (tick), `notices/schemas.py`, `notices/routes.py`, `notices/service.py` (runs in detail, settlement offer, complete with run / choice), `notices/boards.py` (actions); tests `test_notice_trigger_hooks.py` | T111 |
| T113 | P2 | frontend-dev | `workflow-builder/[id]/_designer.tsx` (+ tests) | T107 |
| T114 | P2 | frontend-dev | `lib/types.ts`, `lib/endpoints.ts`, `notices/desk/**` (actions), `notices/[id]/**` (runs, decisions, settlement offer) (+ tests) | T107 |
| T115 | P2 | orchestrator | gates + browser check | T110–T114 |
| T120 | P3 | db-engineer | `notices/models.py` (NoticeDepartmentViewer), `app/models.py`, `0092_notice_dept_viewers.py` | T115 |
| T121 | P3 | backend-dev | `notices/portfolio.py` (new), `notices/access.py`, `notices/admin.py`, `notices/schemas.py`, `notices/routes.py`; tests `test_notice_portfolio.py`, `test_notice_department_view.py` | T120 |
| T125 | P3 | backend-dev | `notices/reports.py`, `notices/digest.py` (new), `notices/schemas.py`, `notices/routes.py`, `jobs/tasks.py` + `jobs/celery_app.py` (digest beat); tests `test_notice_reports.py`, `test_notice_digest.py` | T121 |
| T122 | P3 | frontend-dev | `lib/types.ts`, `lib/endpoints.ts`, `notices/portfolio/**` (portfolio + report page) (+ tests) | T115 |
| T126 | P3 | frontend-dev | `notices/department/**` (new), `admin/_notice-routing.tsx`, `notices/_nav.tsx`, `notices/page.tsx` (role landing) (+ tests) | T122 |
| T123 | P3 | orchestrator | gates + browser check | T120–T126 |
| T124 | all | qa-engineer | `verification.md` (A5) | T123 |

Order and safety:
- The backend tasks inside a phase run one after another, because they share `routes.py`, `service.py` and
  `identify.py`. Frontend tasks run beside them against the frozen contract with mocked API calls.
- **No migration is applied to the dev database without the user's OK.** Tests use `legal_clm_test`.
- No paid AI call in any task: `-e MOCK_CLAUDE=true` on every container command; the category agent is the only AI
  touch and it adds no call.
- No paid court call: the hearing upkeep runs inside existing syncs; nothing new fetches.

## A5.23 Test strategy (each test names the failure it guards)
- **Status:**
  - every rule and boundary (today, −1, −30, −31, 365 / 366 days, each decided word, `disposed_on`, a decided
    outcome, no court case, closed);
  - the row value, the filter and the counts agree;
  - period counts use court dates (a case decided in 2015 and opened today is not "decided in 30 days");
  - `local_today` in Asia/Kolkata at 23:00 UTC is the next day.
- **Hearings:**
  - link adds a row only for a future date;
  - a moved future date gives `moved` + a new row;
  - a passed date gives "outcome due" with the pre-filled next date;
  - a person-added date merges with the court's;
  - `result` is required for order_passed / decided;
  - `next_date` must come after the hearing;
  - permissions (owner / U / other user → 403);
  - corrections are audited.
- **Intake:** a court-found case reaches `in_court` after Acknowledge; a paper notice still runs its reply steps;
  the migration rewrite runs up and down on the test database.
- **Review / bulk:** owner, U and others; idempotent; one hidden id fails alone; one audit row per changed notice.
- **Department / risk:** the list comes from the form JSON; values outside it are a 422; a person's department
  survives a later AI suggestion; the mock agent returns a department.
- **Notice workflows (triggers):**
  - each trigger fires once (the unique key), with catch-up after a missed tick;
  - no matching workflow → no run;
  - a decision needs a valid choice;
  - `when_risk` skips the approval, but never for a case with no risk set;
  - `due_days` counts from the anchor;
  - a moved hearing cancels its run;
  - closing cancels open runs;
  - send-back stays inside the run;
  - the builder's rules 422.
- **Executives:**
  - the portfolio matrix equals the cases filters;
  - department viewers see only their department or their business-contact cases, read-only, and never a hidden
    title in the digest;
  - the digest is sent once per week per person and no email goes out while emails are off;
  - the report's JSON and Excel carry the same numbers;
  - an export writes an audit row.
- **Ask Aegis:** the assistant's case state equals the row's `court_status`.
- **Frontend:**
  - rail links carry the right query;
  - the outcome form pre-fills;
  - the bulk result is shown inline;
  - the tracker collapses when `in_court`;
  - decision choices are required;
  - the print page renders without the app shell.

## A5.24 Decisions (with the rejected alternative)
- **Hearings tracked from the case file's opening only.** Rejected: rows for the record's whole history, which would
  give 92 "outcomes to record" on one dev case.
- **Event-started work is notice workflows with a trigger** (called "Notice workflows", not "playbooks", which
  already means contract review), so the builder, teams, SLAs and approvals are reused. Rejected:
  a separate rule engine and editor.
- **The opened run stays on the notice pin; other runs go in a new table.** Rejected: moving every pin into runs,
  which is a riskier data move for no user gain.
- **Approvals follow risk** (D5). Rejected: value-based Authority limits, which need money.
- **PDF by printing a page.** Rejected: a new PDF library on the backend.
- **Department viewers are an explicit admin list.** Rejected: guessing from teams or job titles. Users have no
  department field.
- **Court status is one SQL expression.** Rejected: a stored column refreshed nightly.
- **Limitation periods are due days the admin sets.** Rejected: Aegis computing limitation, which is legal judgment.

## A5.25 Risks and not covered
- Court data freshness limits the status. Dev runs live sync. Where sync is off, the freshness line says so.
- `DECIDED_WORDS` comes from dev data; an unknown finishing word reads as no_date / stale until it is added.
- On dev, 76 cases have no owner (no routing rule) and none has a department or risk until people set them. The Fix
  list and bulk bar are the way through.
- The workflow-board scan caps "waiting on me" / "blocked" at 500 open cases.
- The digest is in-app only in dev (`NOTICE_EMAILS_ENABLED=false`).
- Not covered (not asked for, or later):
  - money of any kind;
  - an external counsel login;
  - counsel performance;
  - saved views;
  - an AI one-line case summary (one paid call per case, to be decided later);
  - Excel export of All cases;
  - limitation calculation.
