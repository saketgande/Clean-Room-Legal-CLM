# Implementation Plan: Offensive-content masking for trademark web search results

Feature ID: 019-trademark-web-result-masking
Spec: specs/019-trademark-web-result-masking/spec.md (APPROVED)
Status: APPROVED   <!-- DRAFT | APPROVED — only the user approves -->

## Summary of the design

Screen the Serper web results inside `TrademarkService.search_similar` after the
sources are gathered and **before** the run is saved. A flagged result is replaced
in the response by a placeholder (position only, no text). The original text goes
into a short-lived Redis stash scoped to org + user + search. A new reveal endpoint
returns it on request and writes an audit row. Logout purges the user's stash.
No database tables or migrations are needed.

## Decisions and why

| Decision | Reason |
|---|---|
| Screen in `TrademarkService.search_similar`, not in the provider | The service knows the user and org (needed for the stash) and runs before `save_search_run`, so abusive text is never written to `trademark_search_run` |
| Redis stash, not a DB table | Short-lived, per-user, deleted on logout; no migration; Redis is already used for similar per-user state |
| Stash lifetime = session | Key TTL is `refresh_token_expire_days` (the longest a login can last); logout deletes the user's keys earlier |
| Fail closed | If the filter or the stash raises, every web result is hidden and `screening_failed` is set |
| Word list in a data file, not in code | The product team edits a file, not Python; three scripts in one file |
| No migration, no new model | `models.py` registry and Alembic untouched |

## Matching rules (implements FR-2, FR-13)

1. Normalise text: Unicode NFKC, case-fold, strip accents.
2. Look-alike map: `@ 4 -> a`, `3 -> e`, `1 ! | -> i`, `0 -> o`, `5 $ -> s`, `7 -> t`.
3. Test each token (split on whitespace and punctuation) and flag it only when the
   normalised token EQUALS a listed word (whole-word match). A longer word that merely
   contains a listed word is NOT flagged, and there is no known-harmless list. Spellings
   and inflections that matter (plurals, -ing, -er forms, common misspellings) are
   listed explicitly in the word file. A result is flagged if any one token is.
4. Catch separated letters ("f u c k", "f.u.c.k") by also joining runs of
   single characters into one token before testing.
5. The list is English only (FR-13): Hindi and Hinglish terms are not listed.
6. The checked text is title + snippet + link address. Only the matched result is
   hidden; neighbouring results are unaffected.

## API contract (frozen)

### Changed: `POST /trademarks/search-similar`
Permission: `trademark:search` (unchanged). Request unchanged.

`sources.web_search` gains two fields; `results` may now contain placeholders:

```json
{
  "status": "complete",
  "provider": "serper_dev",
  "hidden_count": 2,
  "screening_failed": false,
  "results": [
    {"title": "...", "url": "...", "snippet": "...", "relevance": "context_only"},
    {"hidden": true, "index": 1, "reason": "offensive_language"}
  ]
}
```

- `index` is the 0-based position of the result in the web list and is the reveal handle.
- A placeholder contains NO title, url or snippet.
- `hidden_count` equals the number of placeholders (also when `screening_failed`).
- For every other source both new fields take their defaults (`0` and `false`).

### New: `POST /trademarks/search-similar/{query_id}/reveal`
Permission: `trademark:search`. Org and user scoped.

Request: `{"indexes": [1, 3]}` or `{"indexes": null}` for all hidden results.

Response 200:
```json
{
  "query_id": "srch_ab12cd34",
  "results": [
    {"index": 1, "title": "...", "url": "...", "snippet": "..."}
  ]
}
```

| Status | When |
|---|---|
| 404 | `query_id` unknown, expired, belongs to another user or org, or the user logged out ("This result is no longer available. Run the search again.") |
| 422 | `indexes` contains an index that was not hidden for this search |
| 429 | Rate limit (reuse the existing limiter, 30/minute per user) |

Audit (same transaction): `action="trademark.web_result.reveal"`,
`resource_type="trademark_search"`, `resource_id=query_id`, `org_id`, `actor_user_id`,
`metadata={"revealed_count": n}`. No offensive text in the record.

## Redis stash (frozen)

- Key: `tm:webhide:{org_id}:{user_id}:{query_id}`, a hash `{index: json(title,url,snippet)}`.
- Per-user index set: `tm:webhide:idx:{org_id}:{user_id}` listing the query ids, so logout can
  delete them without scanning.
- TTL on both: `settings.refresh_token_expire_days` days.
- Logout: `purge_user(org_id, user_id)` deletes the index and every key it lists.
  It is best-effort: a Redis error is logged and never fails the logout.
- Redis unavailable at search time: results are hidden, `screening_failed=true`,
  and reveal returns 404.

## Settings (frozen)

New in `app/core/config.py` `Settings`:
- `trademark_web_masking_enabled: bool = True` (env `TRADEMARK_WEB_MASKING_ENABLED`).

Because it is a security-relevant setting (constitution): it is registered in
`validate_runtime_settings()`, which refuses to start a production environment with
it set to `false`, and
`tests/test_phase10_security_hardening.py::test_runtime_settings_accepts_a_correctly_locked_down_production_config`
is updated to keep the fixture complete. `.env.example` gets the line with `true`.

## Frontend contract (frozen, `src/lib/types.ts`)

```ts
export interface HiddenWebResult { hidden: true; index: number; reason: "offensive_language" }

export interface WebSearchSource extends SourceResult {   // extends the existing source type
  hidden_count: number;
  screening_failed: boolean;
}

export interface RevealedWebResult { index: number; title: string; url: string; snippet: string }
export interface RevealWebResultsResponse { query_id: string; results: RevealedWebResult[] }
```

Existing `SourceResult` gets `hidden_count?: number` and `screening_failed?: boolean`
(optional so older saved runs still type-check). `endpoints.ts`:
`trademarksApi.revealWebResults(queryId: string, indexes: number[] | null)`.

## UI (`_search-similar-modal.tsx`)

- Web source header: when `hidden_count > 0`, a notice "N results hidden". When
  `screening_failed`, a warning "These results could not be screened and are hidden".
- A placeholder card shows "This result may contain offensive language" with a
  "View" button. Above the list, "View all" when more than one is hidden.
- After View the real card is shown with a "Hide" button. State is local to the open
  modal (refresh returns to hidden, per the spec).
- 404 from reveal: inline message "This result is no longer available. Run the search
  again." with no further retry.
- Shared primitives only from `@/components/ui` (Button, Badge, MessageBar). Light and
  dark tokens only. Works in demo mode if the surrounding search does (the demo
  search returns no hidden results).

## Path ownership for this feature

| Agent | Files |
|---|---|
| backend-dev | `backend/app/trademarks/content_filter.py` (new), `backend/app/trademarks/reveal_store.py` (new), `backend/app/trademarks/data/offensive_terms.json` (new), `backend/app/trademarks/schemas.py`, `backend/app/trademarks/service.py`, `backend/app/trademarks/routes.py`, `backend/app/auth/routes.py` (one logout call, cross-domain), `backend/app/core/config.py`, `backend/.env.example`, `backend/tests/test_trademark_web_masking.py` (new), `backend/tests/test_phase10_security_hardening.py` |
| frontend-dev | `frontend/src/lib/types.ts`, `frontend/src/lib/endpoints.ts`, `frontend/src/app/(app)/trademarks/intake/_search-similar-modal.tsx`, a vitest file beside it |
| db-engineer | none (no migration) |

## Test plan

Backend (`pytest`): whole word flagged; word containing a listed word flagged;
look-alike and spaced forms flagged; Hindi and Hinglish text not flagged; clean
result untouched; non-web sources untouched; placeholders contain no text; counts and
positions; reveal returns text and writes an audit row without the text; reveal for
another user or org is 404; reveal after logout is 404; unknown index is 422;
screening or Redis failure hides everything and sets `screening_failed`; the saved
`trademark_search_run` row contains no flagged text; setting off returns results
as today; production startup refuses the setting off.

Frontend (`vitest`): placeholder rendering, hidden count notice, View, View all,
Hide, 404 message.

CI gates: from `backend/` `ruff check .`, `alembic upgrade head`, `pytest -q`; from
`frontend/` `npm run typecheck` and `npm run test`.

## Risks and open questions

1. **Whole-word matching misses forms that are not listed.** A word glued to another
   word, or an inflection nobody listed, is not flagged. The starter list therefore
   includes common inflections and spellings, and the product team extends the file
   as gaps appear. This is the trade-off the user chose over substring matching.
2. **The starter word list** (English only) will be drafted in the
   backend task for your review. Nothing is released until you have read it.
3. **Saved search runs** keep the placeholders only. Opening an old saved run later
   shows hidden results that can no longer be revealed (their stash is gone). Run
   the search again to see them.
4. **Logging out on one device** removes the stash for all of that user's sessions.
5. Cross-domain touch: one line in `backend/app/auth/routes.py` calls the purge on
   logout.
