# Verification: 019-trademark-web-result-masking (T007)

Date: 2026-12-18. Verifier: qa-engineer. No code changed; the real Serper and Claude APIs were not called; the dev database was not touched (tests use legal_clm_test).

## Verdict

PASS (re-verified after fixes). All 14 acceptance criteria are met by running tests or direct checks. F-1 and F-4 are resolved. No blocking defects; remaining findings are low severity or informational.

## Commands run

| Command | Result |
|---|---|
| `pytest tests/test_trademark_web_masking.py tests/test_trademark_content_filter.py tests/test_trademark_reveal_store.py tests/test_trademarks.py -q` (real conftest) | 94 passed (re-run after English-only change; earlier runs 62, then 92) |
| `pytest tests/test_phase10_security_hardening.py -q --noconftest` (DISABLE_RBAC=false, ONLYOFFICE_URL=, INTAKE_DEMO_AGENTS=false) | 19 passed |
| `ruff check --extend-ignore EXE002 app tests` | All checks passed (no findings at all) |
| `npm run typecheck` (frontend container) | clean, no errors |
| `npx vitest run "src/app/(app)/trademarks/intake"` | 1 file, 6 tests passed |

Not run: the full suites (memory), `npm run lint` (hangs), any browser click-through (see the last section).

## Acceptance criteria

| AC | Evidence | Result |
|---|---|---|
| AC-1 | test_flagged_result_becomes_placeholder_without_text; test_http_search_response_has_no_flagged_text_and_reveal_works (checks raw JSON has no title, snippet or URL); modal test "renders a placeholder without any title or snippet text" | PASS |
| AC-2 | test_multiple_hidden_positions_are_preserved checks hidden_count; modal shows "N results hidden" (_search-similar-modal.tsx:386). I found no test asserting the exact string "3 results hidden". | PASS (code read plus count test) |
| AC-3 | test_clean_results_have_zero_hidden_and_non_web_sources_untouched; modal test "shows no hidden notice when nothing is hidden" | PASS |
| AC-4 | Modal test "View reveals one result and Hide returns it to the placeholder without an API call" | PASS |
| AC-5 | Modal test "View all reveals every hidden result"; backend test_service_reveal_all_when_indexes_null | PASS |
| AC-6a | test_whole_word_is_flagged; direct call: "fuck fentinel" flagged | PASS |
| AC-6 | test_listed_word_inside_a_longer_word_is_not_flagged. Direct call: Gandhi, Class, Assam bank, Scunthorpe, Dickson, cockpit, "the bass guitar" are not flagged. | PASS |
| AC-6c | test_abusive_word_in_a_phrase_is_flagged; direct call: "fuck fentinel" and "Nude Cosmetics" flagged; URL "x.com/fuck-brand" flagged | PASS |
| AC-6b | Rewritten: Hindi (Devanagari) and Hinglish words are NOT flagged. Direct call on the 221-entry English-only list: Devanagari "मादरचोद", "bhosdike", "chutiya", "rand", "sala", "MC" all return False. test_devanagari_and_hinglish tests were updated and pass (94 total). | PASS |
| AC-7 | test_separated_letters_are_flagged, test_look_alikes_are_flagged, plus new star/underscore/stretched-letter tests. Re-run direct check, all flagged: f*ck, f**k, fu_ck, fu@ck, fuuck, fuuuck, sh*t. Not flagged: as, a*, x*y, ***. | PASS |
| AC-8 | test_multiple_hidden_positions_are_preserved (positions [True, False, True], indexes [0, 2]); placeholder keeps `index`; result list length unchanged | PASS |
| AC-9 | New test proving non-web sources are untouched; `_mask_web_results` acts only on `sources["web_search"]`. | PASS |
| AC-10 | test_screening_error_hides_everything_fail_closed; test_stash_failure_hides_everything_fail_closed; modal test "shows a screening-failed warning" | PASS |
| AC-11 | test_reveal_after_purge_is_404; test_logout_purges_the_users_stash; modal test "shows the no-longer-available message on 404" (message shown, new search offered per FE test name; I read only the 404 handling, not the offer text) | PASS |
| AC-11b | test_service_reveal_returns_text_and_audits_without_it (reveal later returns the text); TTL equals refresh-token lifetime (test_ttl_applied_to_key_and_index) | PASS |
| AC-12 | test_service_reveal_other_user_and_other_org_get_404 (stash key includes org and user id); test_http_reveal_errors_and_permission_gate. The response is 404 rather than "refused", which is acceptable and avoids leaking existence. | PASS |
| AC-13 | test_service_reveal_returns_text_and_audits_without_it. Audit action `trademark.web_result.reveal`, with org, actor, resource_id=query_id, timestamp, metadata {revealed_count} only (service.py:498-504). No text in the metadata. | PASS |
| AC-14 | test_masking_disabled_returns_results_as_before | PASS |

## Functional requirement gap check

| FR / item | Finding |
|---|---|
| FR-9 | `purge_user` is called in the logout route (auth/routes.py:176). The TTL is refresh_token_expire_days (tests exist). The purge is best-effort; a failure only logs a warning, and the TTL then bounds it. The purge removes all of that user's stashes, i.e. every session of the user (F-3). |
| FR-10 | Placeholders keep their position and index; the result count is unchanged. PASS. |
| FR-11 | Only `web_search` is touched. PASS. |
| FR-12 | Both a screening exception and a stash failure hide every web result and set `screening_failed`. Tested. Note that when nothing is flagged, no stash is attempted, so there is no failure then. PASS. |
| FR-14 | The setting `trademark_web_masking_enabled` defaults to True. `validate_runtime_settings` refuses off in production (config.py:481); test_trademark_web_masking_off_refused_in_production_but_fine_in_dev passes. The word list is a JSON data file, separate from the code. PASS. |
| FR-15 | Masking runs on the service response after the provider call, so it does not depend on the mock or real provider. By code read. I did not run it against real Serper (not allowed). |
| Audit has no offensive text | Verified, see AC-13. Hiding writes no audit row (no `write_audit_log` in `_mask_web_results`). |
| Saved TrademarkSearchRun | `save_search_run` is called after masking, so only placeholders are persisted. test_saved_run_contains_no_flagged_text passes. |
| Reveal route | Gated with `require_permission("trademark:search")` plus the trademarks-view screen, rate limited `30/minute`, and org/user scoped via the stash key. test_http_reveal_errors_and_permission_gate passes. |
| Frontend fetch | `revealWebResults` goes through endpoints.ts. A grep of the intake modal found no direct `fetch(` call. PASS. |
| PDF export | The print layout filters with `!isHiddenResult(it)`, so hidden and revealed flagged results are left out of the PDF. The "N result(s)" count still includes hidden ones, and the PDF has no note about omitted results (F-5). |

## Findings

| ID | Severity | Finding |
|---|---|---|
| F-1 | RESOLVED (was medium) | `*`, `_`, `#`, `@` inside a token now act as a dropped character or single-letter wildcard, and stretched letters are reduced. Evidence: f*ck, f**k, fu_ck, fu@ck, fuuck, fuuuck, sh*t all flagged; as, a*, x*y, *** not flagged. |
| F-2 | Low (by design) | Whole-word matching misses glued words (fuckbrand in a URL path without a separator is not flagged), and inflections that are not on the list. The word list must be maintained. |
| F-3 | Low | Logout purges all of the user's stashes, so a second concurrent session of the same user also loses its reveals. Consistent with FR-9 wording ("until the user logs out"). |
| F-4 | RESOLVED (was low) | test_trademark_web_masking.py gained a test proving non-web sources are untouched. |
| F-5 | Info | The PDF export omits hidden results silently, with no "N results omitted" line. |
| F-6 | Info | words that are not on the list are not caught. The list was not reviewed here for completeness or for false positives such as brand names that are also words. The user must approve the list (FR-13). |
| F-7 | Low | A real word that collapses to a listed term when stretched letters are reduced is flagged: "Annal" becomes "anal". Revealable by the user. |
| F-8 | Low | A listed word that is also a surname is flagged as a whole word: "Coons" (inflection of a listed term). Revealable by the user. |
| F-9 | Info (changed) | The word list is now English only (221 entries) on the manager's instruction. Hindi and Hinglish abuse, including rand, sala, lund, lode, chutiya, bhosdike, is intentionally NOT caught, so such text will be shown unmasked. "nude" stays listed ("Nude Cosmetics" flagged); mc and bc are unlisted. This is a product decision to be aware of, not a defect. |

No FAIL items.

## Manual check the user should do

Prerequisite: the stack is up with MOCK_SERPER=false and a real Serper key. Open http://localhost:3000/trademarks/intake.

1. Run a similarity search for a name likely to return web results, for example a name that appears next to swear words online. If none are hidden, no "hidden" notice should show (AC-3).
2. If some results are hidden, check that the web source shows "N results hidden" and that each hidden card shows no title, snippet or link (AC-1, AC-2). Check that the positions in the list are kept.
3. Click "View" on one card: the original text appears. Click "Hide": the placeholder returns without a new search (AC-4). Click "View all" (AC-5).
4. In the browser network tab, confirm that the search response has no offensive text and that text arrives only in the POST to `/trademarks/search-similar/<id>/reveal`.
5. Log out, log back in, go back to the old results page (or use another tab with the old results) and click "View". You should see the "no longer available" message and the offer of a new search (AC-11).
6. Export the PDF while some results are hidden or revealed: the flagged results must not be in the file.
7. Check light and dark themes for the placeholder card.
8. Test disguised words such as f*ck or fuuck; they should now be hidden.
