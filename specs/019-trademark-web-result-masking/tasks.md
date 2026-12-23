# Task Breakdown: Offensive-content masking for trademark web search results

Feature ID: 019-trademark-web-result-masking
Plan: specs/019-trademark-web-result-masking/plan.md (APPROVED)
Status: APPROVED   <!-- DRAFT | APPROVED — only the user approves -->

Legend: `[P]` = may run in parallel with other `[P]` tasks of the same wave
(they share no files). `dependsOn` lists the tasks that must be done first.

## Wave 1 (backend building blocks and frontend contract, all independent)

- **T001** [P] backend-dev: Word-matching engine and word list (FR-1, FR-2, FR-13,
  FR-14). Normalisation, look-alike map, WHOLE-WORD matching only (no substring, no
  harmless list), separated-letter detection, loader for
  `offensive_terms.json` (`terms` for en only; Hindi and Hinglish removed on the manager's instruction). Draft the starter
  list including common inflections and spellings. Unit tests for every matching
  rule. dependsOn: none.
  Files: `backend/app/trademarks/content_filter.py` (new),
  `backend/app/trademarks/data/offensive_terms.json` (new),
  `backend/tests/test_trademark_content_filter.py` (new).

- **T002** [P] backend-dev: Reveal stash (FR-3, FR-6, FR-9, FR-12). Redis stash with
  per-user index, session-length TTL, `stash()`, `fetch()` and `purge_user()`, all
  failing safe. Tests with a fake Redis.
  dependsOn: none.
  Files: `backend/app/trademarks/reveal_store.py` (new),
  `backend/tests/test_trademark_reveal_store.py` (new).

- **T003** [P] backend-dev: Setting and production guard (FR-14).
  `trademark_web_masking_enabled`, registered in `validate_runtime_settings()`, the
  hardening test fixture, and `.env.example`.
  dependsOn: none.
  Files: `backend/app/core/config.py`, `backend/.env.example`,
  `backend/tests/test_phase10_security_hardening.py`.

- **T004** [P] frontend-dev: Types and API client (contract only, no UI yet).
  `HiddenWebResult`, `RevealedWebResult`, `RevealWebResultsResponse`, optional
  `hidden_count` and `screening_failed` on the source type, and
  `trademarksApi.revealWebResults`. Copied exactly from plan.md.
  dependsOn: none.
  Files: `frontend/src/lib/types.ts`, `frontend/src/lib/endpoints.ts`.

## Wave 2 (backend integration, then the screen)

- **T005** backend-dev: Wire it together (FR-3, FR-5, FR-6, FR-7, FR-10, FR-11,
  FR-12, FR-15, and the audit and permission rules). Schema changes; screening inside
  `TrademarkService.search_similar` before `save_search_run`; the reveal endpoint
  with the audit row and rate limit; the logout purge call in `app/auth/routes.py`;
  integration tests covering AC-1 to AC-14.
  dependsOn: T001, T002, T003.
  Files: `backend/app/trademarks/schemas.py`, `backend/app/trademarks/service.py`,
  `backend/app/trademarks/routes.py`, `backend/app/auth/routes.py`,
  `backend/tests/test_trademark_web_masking.py` (new).

- **T006** frontend-dev: Search modal UI (FR-4, FR-5, FR-7, FR-8, FR-12).
  Placeholder card, hidden count notice, "could not be screened" warning, View,
  View all, Hide, and the "no longer available" message; vitest tests.
  dependsOn: T004.
  Files: `frontend/src/app/(app)/trademarks/intake/_search-similar-modal.tsx`,
  `frontend/src/app/(app)/trademarks/intake/_search-similar-modal.test.tsx` (new).

## Wave 3 (verification)

- **T007** qa-engineer: Verify every acceptance criterion AC-1 to AC-14 against the
  running stack and the test suites, and write the report.
  dependsOn: T005, T006.
  Files: `specs/019-trademark-web-result-masking/verification.md`.

## Parallel-safety check

- Wave 1: T001, T002, T003 and T004 touch four disjoint sets of files, so all four
  can run together. `backend/app/core/config.py` is touched only by T003.
- Wave 2: T005 and T006 touch disjoint files (backend vs frontend).
- No migrations, so no Alembic ordering concerns.
- Shared hotspots: `frontend/src/lib/types.ts` and `endpoints.ts` are touched only by
  T004; `backend/app/auth/routes.py` only by T005.

## Checkpoint before release

After T001, the starter word list must be read and
approved by the user. The feature is not released until they are.

## Workload

| Agent | Tasks |
|---|---|
| backend-dev | T001, T002, T003, T005 |
| frontend-dev | T004, T006 |
| qa-engineer | T007 |
| db-engineer | none |
