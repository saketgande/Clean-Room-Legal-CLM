# Task Breakdown: Legal Notice Management with Court-Record Sync

Feature ID: 018-legal-notice-court-sync
Plan: ./plan.md (APPROVED)
Created: 2026-11-30
Status: APPROVED   <!-- DRAFT | APPROVED — only the user approves -->

## Format

`- [ ] T00N [P] (agent) Description — dependsOn: T00X, T00Y — files: path/one, path/two`

- `[P]` = may run in parallel with other `[P]` tasks in the same wave (no shared files).
- Paths are relative to the repo root; `be/` = `backend/`, `fe/` = `frontend/src/`,
  `notices/` (frontend) = `fe/app/(app)/notices/`.
- Every task names its requirements `(FR-N)`; plan.md sections are the detailed spec
  for each task (Interface freeze, Component design, Test strategy).
- Shared hotspots serialize: `be/app/models.py` (T001 only), `be/app/main.py`
  (T004 → T017 → T019), `be/app/jobs/{tasks,celery_app}.py` (T015 → T020 → T023 →
  T024 → T025), `be/app/notices/court/{routes,service,sync}.py` (T019 → T020 → T021 →
  T022 → T023 → T024 → T025), `fe/lib/{types,endpoints,api}.ts` (T026 only),
  `notices/page.tsx` (T027 → T034), `notices/[id]/page.tsx` (T028 → T031 → T033).
  `fe/components/ui.tsx` is not touched.
- Migrations: T001 (`0084_notice_court_sync`) then T003 (`0085_notice_assigned_perm`),
  never in parallel.

## Waves

### Wave 1 — Foundation
- [ ] T001 (db-engineer) Rewrite notice models + new court models + `LegalEntity.aliases` + `IntakeTeamMember.is_lead` (one lead per team) + registry; migration `0084_notice_court_sync` on head `0083_teams_bot` (drops `notice`, `notice_document`, `notice_event`, keeps `notice_ref_seq`; creates 13 tables; working downgrade) (FR-001, FR-002, FR-005, FR-012, FR-017, FR-018, FR-047, FR-049, FR-066, FR-074, FR-084, FR-102) — dependsOn: — — files: be/app/notices/models.py, be/app/notices/court/__init__.py, be/app/notices/court/models.py, be/app/parties/models.py, be/app/intake/models.py, be/app/models.py, be/alembic/versions/0084_notice_court_sync.py
- [ ] T005 [P] (backend-dev) Settings, permissions and test harness: court settings + `validate_runtime_settings` problems; `notice:assigned` in rbac defaults; menu catalog read perms; conftest forces `MOCK_ECOURTS` + `COURT_SYNC_ENABLED=true`; locked-down production fixture + two new court cases; dev compose + env examples (FR-080, FR-095, FR-096, FR-097, FR-098, FR-100) — dependsOn: — — files: be/app/core/config.py, be/app/core/rbac.py, be/app/menu_security/catalog.py, be/tests/conftest.py, be/tests/test_phase10_security_hardening.py, docker-compose.override.yml, deploy/backend.env.example, be/.env.example
- [ ] T026 [P] (frontend-dev) Typed client: replace the "Notice register" block in types.ts, extend `LegalEntity` / `IntakeTeamMember`; replace `noticesApi`, add `courtApi`, `noticeAdminApi`; `apiBlob` in api.ts; `shared.ts` labels/tones/match-method text (delete TS `computeDue`) + `shared.test.ts` (FR-045, FR-055, FR-060, FR-099) — dependsOn: — — files: fe/lib/types.ts, fe/lib/endpoints.ts, fe/lib/api.ts, notices/shared.ts, notices/shared.test.ts

### Wave 2
- [ ] T003 [P] (db-engineer) Data migration `0085_notice_assigned_perm`: grant `notice:assigned` to member/approver/legal_reviewer and VIEW screen access on `notices`/`notice_detail` for existing orgs; downgrade removes them (FR-100) — dependsOn: T001 — files: be/alembic/versions/0085_notice_assigned_perm.py
- [ ] T004 [P] (backend-dev) **Cut-over + frozen schemas**: write `notices/schemas.py`, `notices/court/schemas.py`, the three AI output models in `ai/schemas.py`; delete old `service.py`, `routes.py`, `dependencies.py`, `extraction.py`; unregister the old notices router in `main.py`; delete `test_notice_extraction.py`, `test_notice_deadline_posture.py` (FR-013, FR-014, FR-016, FR-086) — dependsOn: T001 — files: be/app/notices/schemas.py, be/app/notices/court/schemas.py, be/app/ai/schemas.py, be/app/notices/service.py (delete), be/app/notices/routes.py (delete), be/app/notices/dependencies.py (delete), be/app/notices/extraction.py (delete), be/app/main.py, be/tests/test_notice_extraction.py (delete), be/tests/test_notice_deadline_posture.py (delete)
- [ ] T027 [P] (frontend-dev) Notices list (screen 1): tabs (queue tabs only when `viewer.can_see_all`), StatCard row, filters with URL state, notice table (deadline + source label, unconfirmed label, court status + sync badge, ack state, duplicate flag, row links per tab), upload + outgoing modals, empty states; `_notice-table.test.tsx` (FR-001, FR-043, FR-044, FR-045, FR-103) — dependsOn: T026 — files: notices/page.tsx, notices/_filters.tsx, notices/_notice-table.tsx, notices/_upload-modal.tsx, notices/_outgoing-modal.tsx, notices/_notice-table.test.tsx
- [ ] T028 [P] (frontend-dev) Notice detail core (screen 2, no court panel yet): page layout, document viewer (audited content endpoint, PDF/image/text), reading panel with checks + confidence, shared review form with debounced deadline preview, deadlines panel (kinds, source labels, Confirm/Replace/Cancel/Add, history) (FR-006, FR-013, FR-015, FR-023–FR-027, FR-099) — dependsOn: T026 — files: notices/[id]/page.tsx, notices/[id]/_document-viewer.tsx, notices/[id]/_reading-panel.tsx, notices/[id]/_review-form.tsx, notices/[id]/_deadlines-panel.tsx
- [ ] T029 [P] (frontend-dev) Admin → Notices: NAV group + "Notice routing" tab (rules table with reorder, categories add/rename/reorder/deactivate, edit-rule modal) + "Court data" tab (sync-off warning, spend by purpose vs budget, health counts, provider status + Check provider, aliases list, budget/threshold form, schedule text); `_notice-routing.test.tsx` (FR-012, FR-017, FR-018, FR-081–FR-085, FR-097) — dependsOn: T026 — files: fe/app/(app)/admin/page.tsx, fe/app/(app)/admin/_notice-routing.tsx, fe/app/(app)/admin/_court-data.tsx, fe/app/(app)/admin/_notice-routing.test.tsx
- [ ] T030 [P] (frontend-dev) Aliases chip editor on legal entities + "Lead" toggle per team member (one per team) (FR-020, FR-058) — dependsOn: T026 — files: fe/app/(app)/admin/_parties-register.tsx, fe/app/(app)/admin/_roles-teams-forms.tsx

- [ ] T036 [P] (frontend-dev) Follow-up found in T030: keep `is_lead` when the inline team editor rebuilds member lists (capacity edits and "+ Add to team" would otherwise clear the team lead) (FR-020) — dependsOn: T030 — files: frontend/src/app/(app)/admin/_roles-teams.tsx

### Wave 3
- [ ] T006 [P] (backend-dev) AI agents: `notice_reading_agent`, `notice_order_deadline_agent`, `notice_email_triage_agent` (@1.0.0) in agent catalog, gateway call shapes + `_AGENT_OUTPUT_MODELS`, prompts with `UNTRUSTED_INPUT_GUARD`; remove `notice_extraction_agent`; mock payloads (FR-002, FR-013, FR-014, FR-086) — dependsOn: T004 — files: be/app/ai/agent_catalog.py, be/app/ai/gateway/features.py, be/app/ai/prompt_versions.py, be/app/integrations/_claude_mock.py, be/tests/test_ai_gateway_phase3.py, be/tests/test_agent_catalog.py
- [ ] T007 [P] (backend-dev) eCourtsIndia client + mock provider (the only HTTP caller; typed errors CaseNotFound/OutOfCredits/AuthFailed/RateLimited/ProviderDown/FormatChanged; `get_court_provider()` None when gate off); `test_ecourts_provider.py` on `httpx.MockTransport` (FR-048, FR-075–FR-079, FR-095) — dependsOn: T005 — files: be/app/integrations/ecourts.py, be/app/integrations/_ecourts_mock.py, be/tests/test_ecourts_provider.py
- [ ] T008 [P] (backend-dev) Access, history, deadlines, checks: `visible_filter` / `get_visible_notice` (404 rule), owner-or-U guard, `dependencies.py`, event/audit helper, `count_deadline` (+ service/order_date anchors, labels, supersede on recount), reminder stage per deadline, the four code checks + `settle_review`; rewrite `test_notice_deadlines.py`, edit `test_notice_reminder_stages.py` (FR-011, FR-015, FR-023–FR-028, FR-034, FR-047, FR-064, FR-080, FR-081) — dependsOn: T004 — files: be/app/notices/access.py, be/app/notices/history.py, be/app/notices/dependencies.py, be/app/notices/deadlines.py, be/app/notices/checks.py, be/tests/test_notice_deadlines.py, be/tests/test_notice_reminder_stages.py
- [ ] T031 [P] (frontend-dev) Detail actions: ownership panel, timeline, action bar driven by `allowed_actions`, action modals (Reassign, Record response, Escalate, Not ours with required reason, Move to Legal Intake, Close, Mark sent, Draft reply copy-only); wire into the detail page; `_action-bar.test.tsx` (FR-021, FR-029–FR-042, FR-047) — dependsOn: T028 — files: notices/[id]/page.tsx, notices/[id]/_ownership-panel.tsx, notices/[id]/_timeline.tsx, notices/[id]/_action-bar.tsx, notices/[id]/_action-modals.tsx, notices/[id]/_action-bar.test.tsx
- [ ] T032 [P] (frontend-dev) Needs review page (screen 3) + reports page (eight FR-046 reports) + drop `create_notice` copy from the assistant workspace (FR-011, FR-015, FR-046) — dependsOn: T028 — files: notices/[id]/review/page.tsx, notices/reports/page.tsx, fe/components/assistant-workspace.tsx
- [ ] T034 [P] (frontend-dev) Possible new cases tab (screen 5): candidate table, matched-name highlight, "Similar name" badge, Accept / Dismiss with confirm, pagination, empty state; mount in the list page (FR-089–FR-093) — dependsOn: T027 — files: notices/_possible-cases.tsx, notices/page.tsx

- [ ] T037 [P] (frontend-dev) Follow-up found in T031: Draft reply modal can generate an AI draft via `noticesApi.draftReply` (FR-029) — dependsOn: T031 — files: frontend/src/app/(app)/notices/[id]/_action-modals.tsx, frontend/src/app/(app)/notices/[id]/_action-bar.tsx

### Wave 4
- [ ] T009 [P] (backend-dev) Registration + reading: `ingest_upload` (size, empty, MIME allowlist, magic sniff, ClamAV) + `register_notice` (store bytes, sha256, rows, duplicate flag, delete-bytes-on-failure); `run_reading_job` (Documents reader → extract_text → OCR; gateway call; no heuristic fallback; court reference → queue matching else settle); `test_notice_registration.py`, `test_notice_reading_checks.py` (FR-001–FR-016) — dependsOn: T006, T008 — files: be/app/notices/registration.py, be/app/notices/reading.py, be/tests/test_notice_registration.py, be/tests/test_notice_reading_checks.py
- [ ] T010 [P] (backend-dev) Routing + alerts: `select_rule` (specificity, order), team → `pick_from_pool` round-robin (new keyword args) → lead → default team → admins; priority rule; alert email/in-app with minimal body; `run_ack_watch` (remind at limit, lead at 2×); `is_lead` in team schemas + `_uses` blocks deleting a team a rule uses; `test_notice_routing_ack.py` (FR-017–FR-022, FR-042, FR-043) — dependsOn: T008 — files: be/app/notices/routing.py, be/app/notices/alerts.py, be/app/intake/teams.py, be/app/intake/schemas.py, be/tests/test_notice_routing_ack.py
- [ ] T011 [P] (backend-dev) Admin + reports + aliases API: categories CRUD/reorder + defaults, routing rules CRUD/reorder (org checks), reports filtered by visibility; `aliases` on legal entity routes/service; `test_notice_admin.py` (FR-012, FR-017, FR-046, FR-058) — dependsOn: T008 — files: be/app/notices/admin.py, be/app/notices/reports.py, be/app/parties/routes.py, be/app/parties/service.py, be/tests/test_notice_admin.py
- [ ] T012 [P] (backend-dev) Provider gateway layer: `court/policy.py` (prices, tiers, stale days, limits) + `court/provider_calls.py` (gate check, ledger-based per-minute/hour caps, spend ledger rows, purpose tags) (FR-075–FR-079, FR-082, FR-095) — dependsOn: T007 — files: be/app/notices/court/policy.py, be/app/notices/court/provider_calls.py
- [ ] T033 (frontend-dev) Court panel (one label per value, "not available from source", provider/checked times, hearings, orders, changes, manual facts, portal link, Refresh now with 3 s polling + outcome, Link/Unlink, Enter facts modal, Full history modal, gate-off bar) + Confirm match page (screen 4: candidates, search by CNR / case number / party name, Leave unlinked); mount panel in detail page; `_court-panel.test.tsx` (FR-050–FR-065, FR-073, FR-074, FR-076) — dependsOn: T031 — files: notices/[id]/page.tsx, notices/[id]/_court-panel.tsx, notices/[id]/_court-panel.test.tsx, notices/[id]/match/page.tsx

- [ ] T038 [P] (frontend-dev) Follow-up found in T033: court panel lists hearings and resumes polling when a run is already in progress on load (FR-059, FR-063) — dependsOn: T033 — files: frontend/src/app/(app)/notices/[id]/_court-panel.tsx, frontend/src/app/(app)/notices/[id]/_court-panel.test.tsx

- [ ] T039 (backend-dev) Follow-up found in T012: spend-ledger rows written and committed in their own session so a caller rollback can't erase a billed call (FR-082) — dependsOn: T012 — files: backend/app/notices/court/provider_calls.py, backend/tests/test_court_provider_calls.py

### Wave 5
- [ ] T013 (backend-dev) Notices service + drafting: list/summary/detail/serialize (incl. `allowed_actions`, `viewer`), patch, acknowledge, reassign, draft reply, record response, escalate, not ours, move to intake, close (once), mark sent, duplicate clear, legal hold, soft delete (hold → 409 with committed audit row), document content (audited), review, read again, search (ILIKE + FTS); edit `test_notice_response_draft.py`; `test_notice_actions.py` (FR-021, FR-029–FR-047, FR-102) — dependsOn: T009, T010, T011 — files: be/app/notices/service.py, be/app/notices/drafting.py, be/tests/test_notice_response_draft.py, be/tests/test_notice_actions.py
- [ ] T014 [P] (backend-dev) Mailbox hooks: `mail.is_legal_notice` + `file_email_as_notice` (email body + attachments through the same checks, idempotent per source message); one hook in M365 `poll_mailbox`, one in Gmail sync; `test_notice_mailbox.py` (FR-002, FR-003, FR-007) — dependsOn: T009, T006 — files: be/app/notices/mail.py, be/app/intake/ingest.py, be/app/intake/gmail_sync.py, be/tests/test_notice_mailbox.py
- [ ] T015 [P] (backend-dev) Phase A jobs: `_run_ai_job` branch `notice_reading`; tasks `notice_ack_watch` (*/15), rewritten `send_notice_reminders`, `deliver_notice_emails`; beat entries (FR-016, FR-022, FR-024, FR-026) — dependsOn: T009, T010 — files: be/app/jobs/tasks.py, be/app/jobs/celery_app.py
- [ ] T016 [P] (backend-dev) Court matching: SC flag → unavailable; CNR lookup (+ refresh-onboard), entity-party check; case number + court; party-name searches per name/alias with filing year ±1; candidates; timeout → needs confirmation; baseline on link; `test_court_matching.py` (FR-048–FR-056, FR-058, FR-059) — dependsOn: T012, T009 — files: be/app/notices/court/matching.py, be/tests/test_court_matching.py

- [ ] T040 [P] (backend-dev) Follow-up found in T014: test the Gmail notice path (AC-002) — dependsOn: T014 — files: backend/tests/test_notice_mailbox.py

### Wave 6
- [ ] T017 (backend-dev) Notices router (rows 1–37) with permission + screen guards, threadpool for upload/attach; register in `main.py`; `test_notice_visibility.py`, `test_notice_search_reports.py`; edit `test_upload_ingest_shared.py` (and `test_screen_level_enforcement.py` only if a guard name moved) (FR-001–FR-047, FR-080, FR-081, FR-099–FR-103) — dependsOn: T013 — files: be/app/notices/routes.py, be/app/main.py, be/tests/test_notice_visibility.py, be/tests/test_notice_search_reports.py, be/tests/test_upload_ingest_shared.py, be/tests/test_screen_level_enforcement.py

### Wave 7
- [ ] T018 [P] (backend-dev) Assistant tools re-pointed: `list_notices`, `read_notice`, `draft_notice_response` on the new service with the same visibility (`notice:assigned`); `create_notice` unregistered; edit `test_assistant_tools_contract_access.py`, `test_query_contracts_tool.py`, `test_async_paths_offload_blocking_work.py` (FR-080) — dependsOn: T017 — files: be/app/ai/tool_runtime.py, be/app/ai/tool_registry.py, be/tests/test_assistant_tools_contract_access.py, be/tests/test_query_contracts_tool.py, be/tests/test_async_paths_offload_blocking_work.py
- [ ] T019 [P] (backend-dev) Court service + router (rows 38–46): panel serialization with provenance labels, Refresh now (5/user/hour → 429 + Retry-After; gate off → gate_closed; already running), search, link, unlink, leave unlinked, manual facts; register court router before notices router in `main.py`; `test_court_panel_refresh.py` (FR-050–FR-065, FR-073, FR-076) — dependsOn: T016, T017 — files: be/app/notices/court/service.py, be/app/notices/court/routes.py, be/app/main.py, be/tests/test_court_panel_refresh.py

### Wave 8
- [ ] T020 (backend-dev) Court tick (single-flight advisory lock in its own key space): process queued matches, link/manual runs → refresh → poll → read → `apply_case_record` baseline; task `court_sync_tick` + beat */2 (FR-048, FR-055, FR-063, FR-066, FR-075) — dependsOn: T019, T015 — files: be/app/notices/court/sync.py, be/app/jobs/tasks.py, be/app/jobs/celery_app.py

### Wave 9
- [ ] T021 (backend-dev) Scheduled checks + change detection: `schedule_due_checks` (daily/weekly/stopped tiers, final checks after disposal), bulk refresh ≤ 50, diff → `court_case_change` rows, hearing deadlines superseded, alerts for hearing/order/status/stage only, once per change; `test_court_sync.py` (FR-066–FR-074) — dependsOn: T020 — files: be/app/notices/court/sync.py, be/tests/test_court_sync.py

### Wave 10
- [ ] T022 (backend-dev) Failure handling + manual facts: not found → refetch → not verified + alert; down ×3 → not verified; out of credits → admin alert + stale; auth → blocked + stop; rate limited → back off; format change → nothing saved + admin alert; stale flag; manual facts labelled then replaced by court value with history; `test_court_failures.py` (FR-075–FR-079, FR-084, FR-085) — dependsOn: T021 — files: be/app/notices/court/sync.py, be/app/notices/court/service.py, be/tests/test_court_failures.py

- [ ] T044 (backend-dev) Follow-up found in T022: a kept manual fact shows as "Entered by" when the court record has no value for that field (FR-060) — dependsOn: T022 — files: backend/app/notices/court/service.py, backend/tests/test_court_failures.py

### Wave 11
- [ ] T023 (backend-dev) Spend + admin court routes (rows 50–52: overview, budget settings, provider check) + gate-state audit; task `court_sync_schedule` + beat 01:00 UTC; threshold alerts 80 %/100 % once per month, never pausing; `test_court_spend_gate.py` (FR-081–FR-083, FR-095–FR-098) — dependsOn: T022 — files: be/app/notices/court/spend.py, be/app/notices/court/routes.py, be/app/notices/court/service.py, be/app/notices/court/sync.py, be/app/jobs/tasks.py, be/app/jobs/celery_app.py, be/tests/test_court_spend_gate.py

### Wave 12
- [ ] T024 (backend-dev) Order deadlines: fetch text for new non-baseline orders (unavailable → owner told, no deadline), job `notice_order_reading` (`_run_ai_job` branch) → order deadline counted from order date, unconfirmed, on every open notice of the case; `test_court_orders.py` (FR-086–FR-088) — dependsOn: T023 — files: be/app/notices/court/orders.py, be/app/notices/court/sync.py, be/app/jobs/tasks.py, be/tests/test_court_orders.py

### Wave 13
- [ ] T025 (backend-dev) Discovery: daily search per entity name/alias (phrase, newest first, 30-day look-back), skip linked/known candidates, similar-name flag; routes 47–49 (list, accept → notice with no category → Needs review, dismiss forever); task `court_discovery` + beat 01:30 UTC; `test_court_discovery.py` (FR-089–FR-094) — dependsOn: T024 — files: be/app/notices/court/discovery.py, be/app/notices/court/routes.py, be/app/notices/court/service.py, be/app/jobs/tasks.py, be/app/jobs/celery_app.py, be/tests/test_court_discovery.py

### Amendment A1 — Search names (built directly at user request)
- [ ] T042 [P] (backend-dev) Search names backend: `app/notices/search_names.py` (list, resolve, create entity, rule variants, AI suggest with fallback, save via parties service + immediate discovery hook), routes 53–57 in `routes.py`, `entity_alias_agent@1.0.0` (catalog, gateway shape + output model, prompt, mock), schemas; `test_notice_search_names.py` (FR-104–FR-110, AC-086–AC-089, AC-091) — dependsOn: T017, T011 — files: backend/app/notices/search_names.py, backend/app/notices/routes.py, backend/app/notices/schemas.py, backend/app/ai/schemas.py, backend/app/ai/agent_catalog.py, backend/app/ai/gateway/features.py, backend/app/ai/prompt_versions.py, backend/app/integrations/_claude_mock.py, backend/tests/test_notice_search_names.py
- [ ] T043 [P] (frontend-dev) Search names UI: types + endpoints, `_search-names-drawer.tsx`, header button in the Notices page; `_search-names-drawer.test.tsx` (FR-104–FR-109) — dependsOn: plan addendum A1 (contract) — files: frontend/src/lib/types.ts, frontend/src/lib/endpoints.ts, frontend/src/app/(app)/notices/_search-names-drawer.tsx, frontend/src/app/(app)/notices/page.tsx, frontend/src/app/(app)/notices/_search-names-drawer.test.tsx
- T025 additionally exposes `discover_entity(db, org_id, entity_id, *, names)` and tests AC-090.

### Wave 14 — Verification
- [ ] T035 (qa-engineer) Verify AC-001…AC-085 against the named tests (pytest node ids per AC) and browser checks on the local stack with `MOCK_ECOURTS` (AC-037, AC-040, AC-049, AC-050, AC-067, AC-080 tab hiding, FR-103 empty states); full CI sequence (`ruff check .`, `alembic upgrade head`, `pytest -q`) and `npm run typecheck` + `npm run test`; write verification.md (all FRs) — dependsOn: T003, T014, T018, T025, T029, T030, T032, T033, T034 — files: specs/018-legal-notice-court-sync/verification.md

### Amendment A4 — Desk redesign (frontend only; plan.md Addendum A4, approved 2026-12-02)
- [ ] T090 [P] frontend-dev — Notices shell: two-space nav, header, landing, My desk (`desk/**`), All cases, workflows redirect (A4.1, A4.2) · dependsOn: — · files: plan A4.5
- [ ] T091 [P] frontend-dev — Case file: next-step banner, tabs summary/papers/court/activity/legal, papers gallery (A4.3) · dependsOn: — · files: plan A4.5
- [ ] T092 [P] frontend-dev — Monitoring: header ids, review queue list + keyboard (A4.4) · dependsOn: — · files: plan A4.5
- [ ] T093 orchestrator — typecheck, vitest, browser check · dependsOn: T090, T091, T092

### Amendment A5 — Hearing cycle, notice workflows and decisions, executive views (plan.md Addendum A5, approved 2026-12-02)

Status: APPROVED   <!-- user, 2026-12-02: "use notice workflows, rename it and approve tasks" -->

Files per task: plan A5.22 (the boundary). "after" = dependsOn. `[P]` = may run beside the other `[P]` tasks of its wave.

**Phase 1: case basics and hearing cycle**
- [ ] T100 [P] db-engineer — Migration `0090_notice_hearings`: notice department / department_source / risk / our_counsel /
  business_contact_user_id; `NoticeHearing` model; court_case_change review columns; data (rows for future next hearings, intake
  workflow + pin rewrite by position); downgrade (A5.21, A5.7) · after: — · files: `notices/models.py`, `notices/court/models.py`,
  `app/models.py`, `alembic/versions/0090_notice_hearings.py`
- [ ] T104 [P] frontend-dev — Types + endpoints for all of A5.10/A5.11; nav (My week · All cases · Fix list); shared `_rail.tsx`; My week
  page (diary, outcomes to record with the side-panel form, recent rulings and changes, rail with period / type / department / risk /
  side / freshness); remove A4 `_groups.ts` + test (A5.8, D9) · after: — (frozen contract, mocked API) · files: `lib/types.ts`,
  `lib/endpoints.ts`, `notices/_nav.tsx`, `notices/_rail.tsx`, `notices/desk/**`
- [ ] T101 backend-dev — `case_status.py` (status / last move / decided / filed / stale expressions, `local_today`, DECIDED_WORDS,
  COURT_STALE_STATES moved here); all A5.10 schemas; `GET /notices/week`, `/cases` (filters, sort, new columns), `/fix`, `/departments`;
  summary hearing source; `identify.is_decided` (A5.3, A5.9, A5.10) · after: T100 · files: `notices/case_status.py`, `notices/schemas.py`,
  `notices/routes.py`, `notices/boards.py`, `notices/service.py` (summary), `notices/court/identify.py` (is_decided); tests
  `test_notice_court_status.py`, `test_notice_week.py`
- [ ] T105 [P] frontend-dev — All cases (search, every filter as URL chips, new columns, bulk bar with inline result, A4 chips/groups
  mapped) and the Fix list page (A5.8) · after: T104 · files: `notices/cases/**`, `notices/fix/**`
- [ ] T106 [P] frontend-dev — Case file: header (status, stale note, risk / department / counsel / business contact editors), Hearings
  card (record outcome, add hearing, record history), Court updates card, tracker collapse on `in_court` (A5.8) · after: T104 · files:
  `notices/[id]/**`
- [ ] T102 backend-dev — `hearings.py` (sync_from_case, outcome, add, outcome-due, pre-fill); hook in `apply_case_record` (+ link path
  if needed); hearing routes; intake shortening (`paper_only`, skipped reply steps, `in_court`, starters without hearings / close,
  `_clean_notice_steps`) (A5.5, A5.7) · after: T101 · files: `notices/hearings.py`, `notices/court/sync.py`,
  `notices/court/identification.py` (link hook), `notices/routes.py`, `notices/workflow.py`, `workflows/builtin.py`,
  `workflows/service.py`; tests `test_notice_hearings.py`, `test_notice_intake_workflow.py`
- [ ] T103 backend-dev — Case basics and review: detail fields, PATCH department / risk / counsel / business contact, departments list,
  category agent returns department (prompt bump), court-updates review (+ day-one "On file" items, `can_review`), close reviews the
  rest, bulk endpoint, allowed_actions, Ask Aegis `_notice_brief` (A5.4, A5.6, A5.10) · after: T102 · files: `notices/service.py`,
  `notices/departments.py`, `notices/routes.py`, `notices/court/identify.py` (prompt / result), `notices/court/identification.py`
  (`_set_category`), `ai/schemas.py`, `ai/prompt_versions.py`, `ai/tool_runtime.py`; tests `test_notice_case_basics.py`,
  `test_notice_court_updates.py`, `test_notice_bulk.py`
- [ ] T107 orchestrator — `make test-db`; ruff, pytest, typecheck, vitest; browser check of My week / All cases / Fix list / case file;
  repo graph · after: T100–T106

**Phase 2: notice workflows and decisions**
- [ ] T110 [P] db-engineer — Migration `0091_notice_triggers`: `NoticeRun`; `criteria.trigger = "opened"` on notice workflows;
  downgrade (A5.21) · after: T107 · files: `notices/models.py`, `app/models.py`, `alembic/versions/0091_notice_triggers.py`
- [ ] T113 [P] frontend-dev — Builder for notice workflows: When (trigger), days before, department / risk conditions, decision choices,
  due days, approval risk, paper-only, business contact assignee (A5.15) · after: T107 · files: `workflow-builder/[id]/_designer.tsx`
- [ ] T114 [P] frontend-dev — P2 types + endpoints; My week "Actions and decisions due"; case file Decisions / runs card, complete with
  choice, settlement offer (A5.15) · after: T107 · files: `lib/types.ts`, `lib/endpoints.ts`, `notices/desk/**`, `notices/[id]/**`
- [ ] T111 backend-dev — Trigger engine: `triggers.py` (fire, pick, run view, complete, cancel), tracker for runs (options, when_risk
  with unknown risk never skipping, due_days, business contact), trigger + conditions in `select_notice_flow` and `_clean_notice_steps`,
  six starter notice workflows (A5.12–A5.14) · after: T110 · files: `notices/triggers.py`, `notices/workflow.py`, `workflows/service.py`,
  `workflows/builtin.py`; tests `test_notice_triggers.py`
- [ ] T112 backend-dev — Triggers and API: order hook in `create_order_deadline`, ruling hook in `record_outcome`, beat
  `notice-workflow-tick` (advisory lock, commit before dispatch), settlement-offer endpoint, complete with `run_id` / `choice`, runs in
  detail, actions on My week (A5.13, A5.15) · after: T111 · files: `notices/deadlines.py`, `notices/hearings.py`, `jobs/tasks.py`,
  `jobs/celery_app.py`, `notices/schemas.py`, `notices/routes.py`, `notices/service.py`, `notices/boards.py`; tests
  `test_notice_trigger_hooks.py`
- [ ] T115 orchestrator — gates + browser check of builder, actions and decisions · after: T110–T114

**Phase 3: executives**
- [ ] T120 [P] db-engineer — Migration `0092_notice_dept_viewers`: `NoticeDepartmentViewer` (A5.21) · after: T115 · files:
  `notices/models.py`, `app/models.py`, `alembic/versions/0092_notice_dept_viewers.py`
- [ ] T122 [P] frontend-dev — P3 types + endpoints; Portfolio page; quarterly report page (print CSS, Print / Save as PDF, Excel
  download) (A5.16, A5.19) · after: T115 · files: `lib/types.ts`, `lib/endpoints.ts`, `notices/portfolio/**`
- [ ] T121 backend-dev — Portfolio, My department and department viewers: `portfolio.py`, `access.visible_filter` (department /
  business contact, read-only), admin CRUD, `/notices/portfolio`, `/notices/department` (A5.16, A5.17, A5.20) · after: T120 · files:
  `notices/portfolio.py`, `notices/access.py`, `notices/admin.py`, `notices/schemas.py`, `notices/routes.py`; tests
  `test_notice_portfolio.py`, `test_notice_department_view.py`
- [ ] T126 frontend-dev — My department page, Department viewers table in Notices admin, role landing in `notices/page.tsx`, nav tabs
  (A5.17) · after: T122 · files: `notices/department/**`, `admin/_notice-routing.tsx`, `notices/_nav.tsx`, `notices/page.tsx`
- [ ] T125 backend-dev — Quarterly report (JSON + Excel, audit on export) and weekly digest (`notify_once` per ISO week, beat Monday
  02:00 UTC, visibility-safe, email only when enabled) (A5.18, A5.19) · after: T121 · files: `notices/reports.py`, `notices/digest.py`,
  `notices/schemas.py`, `notices/routes.py`, `jobs/tasks.py`, `jobs/celery_app.py`; tests `test_notice_reports.py`,
  `test_notice_digest.py`
- [ ] T123 orchestrator — gates + browser check of Portfolio, report print / Excel, My department, admin · after: T120–T126
- [ ] T124 qa-engineer — `verification.md` A5 section: each decision D1–D9 and A5.23 check, pass / fail with evidence · after: T123

**A5 waves**

| Wave | Tasks | Why together |
|---|---|---|
| 1 | T100 ∥ T104 | migration vs frontend types: no shared file |
| 2 | T101 ∥ T105 ∥ T106 | backend vs two disjoint frontend folders |
| 3 | T102 | shares `routes.py` / `identification.py` with T101 / T103 |
| 4 | T103 | shares `service.py` / `routes.py` / `identify.py` |
| 5 | T107 | P1 gate |
| 6 | T110 ∥ T113 ∥ T114 | migration · builder · notices pages: disjoint |
| 7 | T111 | |
| 8 | T112 | shares `notices/workflow`-adjacent files and `routes.py` with T111's outputs |
| 9 | T115 | P2 gate |
| 10 | T120 ∥ T122 | migration vs portfolio pages |
| 11 | T121 ∥ T126 | backend vs department page / admin / nav (T126 after T122 for types) |
| 12 | T125 | shares `schemas.py` / `routes.py` with T121, `jobs/*` hotspot |
| 13 | T123 | P3 gate |
| 14 | T124 | QA |

Hotspots serialized: `app/models.py` + migrations (T100 → T110 → T120), `lib/types.ts` / `endpoints.ts` (T104 → T114 → T122),
`jobs/tasks.py` / `celery_app.py` (T112 → T125), `notices/routes.py` / `schemas.py` / `service.py` (one backend task at a time).

**A5 workload:** db-engineer 3 (T100, T110, T120) · backend-dev 7 (T101, T102, T103, T111, T112, T121, T125) · frontend-dev 7 (T104, T105,
T106, T113, T114, T122, T126) · orchestrator 3 (T107, T115, T123) · qa-engineer 1 (T124). The backend chain is the critical path;
frontend works against the frozen contracts with mocked API calls.

**A5 notes**
- After each migration task run `make test-db`; **never apply 0090–0092 to the dev database without the user's OK**.
- Every container command carries `-e MOCK_CLAUDE=true`. Dev runs live court sync (`COURT_SYNC_ENABLED=true`): no task triggers a sync,
  a refresh, an order download or a Retry on dev. No paid AI or court call anywhere.
- New modules (`case_status.py`, `hearings.py`, `departments.py`, `triggers.py`, `portfolio.py`, `reports.py`, `digest.py`) need
  `docker compose restart backend` before a browser check (reload caveat); the worker restarts itself. Restarting is the
  orchestrator's call, only when the services are already running, and they are left as found.
- Each phase is usable alone; nothing is committed until the user asks.

## Per-agent workload

| Agent | Tasks |
|---|---|
| db-engineer | 2 — T001, T003 |
| backend-dev | 22 — T004–T025 |
| frontend-dev | 9 — T026–T034 |
| qa-engineer | 1 — T035 |

Backend is the critical path (waves 1–13). Frontend runs alongside in waves 1–4
against the frozen contract and finishes long before the backend.

## Task detail notes

- **Red window (T001 → T017).** T001 replaces the notice models, so the old notices
  service no longer imports; T004 removes it and unregisters its router, which makes
  the app import again. From T004 until T017 the app runs with **no notices routes**,
  and these test files fail to collect until their task rewrites them:
  `test_notice_deadlines.py` + `test_notice_reminder_stages.py` (T008),
  `test_notice_response_draft.py` (T013), `test_upload_ingest_shared.py` (T017),
  `test_assistant_tools_contract_access.py`, `test_query_contracts_tool.py`,
  `test_async_paths_offload_blocking_work.py` (T018). The beat entry
  `send-notice-reminders` errors until T015. Each task verifies with its own test
  files plus `ruff check .`; the whole suite is expected green only from T018 on.
  Nothing is committed or pushed mid-implementation; the feature lands as one change.
- **Test database.** After T001 and after T003, run `make test-db` (re-applies
  migrations to `legal_clm_test`) before running tests. Backend tests run inside the
  container: `docker compose exec -e MOCK_CLAUDE=true backend python -m pytest <files> -q`
  (the dev container has a real Claude key; conftest forces every `MOCK_*` anyway, and
  `MOCK_ECOURTS` + `COURT_SYNC_ENABLED` once T005 lands). **No task may call the real
  eCourtsIndia API or spend real Claude credits.**
- **Do not run migrations against the dev database during implementation** unless the
  user asks: 0084 drops today's notice tables. `alembic upgrade head` is verified on
  the test database.
- **New Python modules** need `docker compose restart backend` (uvicorn reload misses
  new files on macOS); the worker restarts itself.
- **Frontend gates:** `npm run typecheck` and `npm run test` from `frontend/`; never
  `npm run lint` (interactive wizard hangs).
- **Repo graph:** regenerate (`python scripts/build_repo_graph.py`) at the start of
  /implement and after the last task.
- **Live-key items** (eCourtsIndia field names, bulk-refresh-status shape, order
  download format, SC lookup, refresh timing) are coded against the mock and the
  plan's assumptions; T007 isolates them in `ecourts.py` so the Phase B field trial
  on a sandbox key changes one file.
