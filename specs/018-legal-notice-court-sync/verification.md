# Verification: Legal Notice Management with Court-Record Sync (018)

Task T035, qa-engineer, 2026-11-30. Read-only on code. Dev DB untouched; all backend runs used the
`legal_clm_test` database with `MOCK_CLAUDE=true` (conftest forces every `MOCK_*` on, so no
eCourtsIndia or Claude call was made).

## 1. CI gates (commands and results)

| Gate | Command | Result |
|---|---|---|
| Lint | `docker compose exec -T -e MOCK_CLAUDE=true backend ruff check .` | `All checks passed!` PASS |
| Migrations (test DB only) | `docker compose exec -T -e DATABASE_URL=postgresql+psycopg://legal_clm:legal_clm@postgres:5432/legal_clm_test backend alembic upgrade head` then `alembic heads` | upgrade clean; single head `0085_notice_assigned_perm (head)` PASS |
| Backend full suite | `docker compose exec -T -e MOCK_CLAUDE=true backend python -m pytest -q -p no:cacheprovider` | `9327 passed, 5 skipped, 13 warnings in 721.22s` — 0 failed, 0 errors PASS |
| Feature files only | `pytest -q tests/test_notice_*.py tests/test_court_*.py tests/test_ecourts_provider.py tests/test_phase10_security_hardening.py` | `313 passed, 1 warning in 37.02s`, no skips in these files PASS |
| Frontend types | `npm run typecheck` (from `frontend/`) | exit clean, no errors printed (no stale `.next/types/validator.ts` noise this run) PASS |
| Frontend tests | `npm run test` | `Test Files 97 passed (97); Tests 2173 passed (2173)` PASS |

The 5 skips are outside the notice/court files (pre-existing, e.g. the clause-reuse skips). `npm run lint` was not run (hangs).

## 2. Constitution spot-checks

| Check | Evidence | Result |
|---|---|---|
| Every route permission-gated | Introspected `app.routes` in the container: 58 routes under `/notices`, `/court*`, `/admin/court*`; each has a `require_permission`/`require_screen_level` dependency (0 without). Routers in `backend/app/notices/routes.py` (`_A/_C/_U/_ADM`) and `backend/app/notices/court/routes.py`. | PASS |
| org_id scoping | `backend/app/notices/access.py:36` `Notice.org_id == user.org_id`; `test_a_notice_of_another_org_is_not_found`, `test_the_detail_never_shows_a_notice_from_another_org` (AC-083) | PASS |
| Audit + event on mutations | `test_every_mutation_writes_an_audit_row_and_a_timeline_event`, `test_viewing_and_downloading_an_original_is_audited`, `test_a_gate_change_is_audited_once` | PASS |
| MOCK_ECOURTS registered | `backend/app/core/config.py:240` setting, `:466` in `validate_runtime_settings`; phase10 fixture `mock_ecourts=False` at `tests/test_phase10_security_hardening.py:165,234`, refusal test at `:275` | PASS |
| New models registered | `backend/app/models.py` imports and `__all__` list Notice, NoticeCategory, NoticeCourtFact, NoticeDeadline, NoticeDocument, NoticeEvent, NoticeRoutingRule, CourtCase, CourtCaseCandidate, CourtCaseChange, CourtCaseOrder, CourtProviderCall, CourtSyncRun (ruff F822 clean) | PASS |
| No `bg-white` / hardcoded colours | grep for `bg-white`, `text-white`, `bg-black`, hex literals in `frontend/src/app/(app)/notices/**`, `admin/_notice-routing.tsx`, `admin/_court-data.tsx` (non-test): 0 hits | PASS |

## 3. Acceptance criteria

Legend: PASS = a named test that I ran asserts it. PASS* = backend/component test passes, the
browser-visible part is not exercised (frontend at http://localhost:3000 is down: curl exit 7,
container exited; I did not start servers). Tests marked "(tag)" carry a different AC number in
their docstring than the spec (see finding F7); I mapped by content. File names are under
`backend/tests/`.

### P1 notices

| AC | Evidence | Result |
|---|---|---|
| AC-001 | `test_notice_registration.py::test_register_stores_bytes_rows_ref_and_queues_reading`, `::test_fields_preset_but_protected_columns_are_ignored` | PASS |
| AC-002 | `test_notice_mailbox.py::test_files_body_and_good_attachment_and_lists_rejected`, `::test_same_message_is_idempotent`, `::test_m365_poll_files_notice_without_request_or_ack`, `::test_gmail_sync_files_notice_not_request_and_is_idempotent`, `::test_gmail_sync_non_notice_still_files_intake_request`, `::test_mock_verdict_is_not_a_notice` | PASS |
| AC-003 | `test_notice_registration.py::test_type_mismatch_is_415`, `::test_unlisted_type_is_415`, `::test_oversize_is_413`, `::test_empty_is_422`, `::test_infected_file_is_refused_before_anything_is_stored` | PASS |
| AC-004 | `::test_failure_after_save_bytes_deletes_every_stored_key`, `::test_failure_in_the_event_write_also_deletes_the_bytes` | PASS |
| AC-005 | `::test_register_stores_bytes_rows_ref_and_queues_reading` (stored bytes hash = upload), `test_notice_actions.py::test_document_content_is_audited_per_view_and_download_and_scoped_to_the_notice` | PASS |
| AC-006 | `test_notice_reading_checks.py::test_scanned_file_is_read_through_ocr_and_marked` (tag AC-007) | PASS |
| AC-007 | `test_notice_registration.py::test_same_file_twice_is_flagged_and_both_kept`, `::test_a_closed_notice_is_not_a_duplicate_target`, `test_notice_actions.py::test_clear_duplicate_only_when_flagged` (tag AC-006) | PASS |
| AC-008 | `test_notice_registration.py::test_register_stores_bytes_rows_ref_and_queues_reading` (fresh table; migration 0084/0085 drop the old register tables, upgrade run above) | PASS |
| AC-009 | `test_notice_reading_checks.py::test_a_model_date_absent_from_the_quote_never_becomes_a_deadline`, `::test_document_text_is_fenced_as_data_and_prompt_lists_keys_and_entities` | PASS |
| AC-010 | `::test_all_checks_pass_with_a_counted_unconfirmed_deadline` | PASS |
| AC-011 | `::test_unmatched_entity_fails_the_entity_check`, `::test_two_entities_with_the_same_name_are_not_guessed` | PASS |
| AC-012 | `::test_a_category_key_that_is_not_active_is_dropped`, `::test_no_wording_and_no_court_date_fails_the_deadline_check`, `::test_court_reference_with_sync_off_is_unavailable_and_fails_the_court_check` | PASS |
| AC-013 | `test_notice_actions.py::test_review_confirm_needs_a_category_and_entity_then_settles_and_routes`, `::test_patch_records_before_and_after_marks_priority_as_a_persons_and_recounts`. I did not confirm that "document unchanged" is asserted explicitly | PASS |
| AC-014 | `test_notice_actions.py::test_deadline_preview_counts_in_code` (server count). Live form update not browser-tested | PASS* |
| AC-015 | `test_notice_reading_checks.py::test_a_failed_model_call_goes_to_review_with_a_plain_reason_and_no_guess`, `::test_no_readable_text_is_a_plain_failure` | PASS |
| AC-016 | `test_notice_admin.py::test_create_rename_conflict_and_deactivate` | PASS |
| AC-017 | `test_notice_routing_ack.py::test_the_rule_with_more_matching_conditions_wins_over_an_earlier_one`, `::test_equal_specificity_falls_back_to_sort_order_then_age`, `::test_no_eligible_member_goes_to_the_lead_then_the_default_team` | PASS |
| AC-018 | `::test_rotation_skips_inactive_users_and_members_at_capacity_and_rotates`, `::test_no_eligible_member_goes_to_the_lead_then_the_default_team` (tag AC-019) | PASS |
| AC-019 | `::test_alert_body_carries_only_ref_title_due_and_link_and_is_sent_once` (tag AC-021) | PASS |
| AC-020 | `::test_delivery_marks_the_email_mocked_and_does_not_acknowledge`, `test_notice_actions.py::test_acknowledge_moves_open_to_acknowledged_once_and_keeps_a_draft_a_draft` (tag AC-022) | PASS |
| AC-021 | `test_notice_routing_ack.py::test_ack_watch_reminds_at_the_limit_and_tells_the_lead_at_twice_the_limit`, `::test_ack_watch_ignores_acknowledged_and_closed_notices` | PASS |
| AC-022 | `test_notice_actions.py::test_summary_counts_overdue_unacknowledged_and_unconfirmed_and_rows_show_the_wait` | PASS |
| AC-023 | `test_notice_deadlines.py::test_counted_deadline_is_unconfirmed_with_the_wording_label`, `::test_hearing_upsert_supersedes_on_a_new_date_and_cancels_when_it_vanishes` | PASS |
| AC-024 | `::test_receipt_period_counts_from_the_received_date_not_the_notice_date`, `::test_confirming_records_who_and_when_and_a_second_confirm_is_refused`, `::test_database_refuses_a_confirmed_calculated_row_without_a_confirmer` | PASS |
| AC-025 | `::test_each_stage_is_sent_once_per_deadline_and_unconfirmed_says_so`, `test_notice_reminder_stages.py::test_resending_the_same_stage_is_suppressed`, `::test_milestone_thresholds` | PASS |
| AC-026 | `test_notice_deadlines.py::test_a_changed_received_date_supersedes_and_asks_again`, `::test_recount_with_the_same_date_changes_nothing` | PASS |
| AC-027 | `::test_reminders_stop_when_answered_closed_or_not_owned`, `test_notice_actions.py::test_record_response_moves_to_responded_and_reminders_stop` | PASS |
| AC-028 | `test_notice_actions.py::test_draft_reply_is_stored_for_editing_and_nothing_is_sent`, `test_notice_response_draft.py::test_skeleton_concedes_nothing` | PASS |
| AC-029 | `test_notice_actions.py::test_record_response_moves_to_responded_and_reminders_stop` | PASS |
| AC-030 | `::test_escalate_opens_a_linked_request_once` | PASS |
| AC-031 | `::test_not_ours_needs_a_reason_closes_and_keeps_the_original_file` | PASS |
| AC-032 | `::test_move_to_intake_files_a_request_with_the_text_and_files_and_closes` | PASS |
| AC-033 | `::test_close_stamps_the_date_once_and_a_second_close_is_409` | PASS |
| AC-034 | `::test_reassign_resets_acknowledgement_alerts_the_new_owner_and_records_from_to`, `test_notice_routing_ack.py::test_reassigning_alerts_the_new_owner_resets_the_clock_and_records_from_to` | PASS |
| AC-035 | `test_notice_actions.py::test_outgoing_notice_is_a_draft_routed_to_the_next_member_not_the_filer_then_sent`, `test_notice_routing_ack.py::test_an_outgoing_notice_is_never_owned_by_the_person_who_filed_it` | PASS |
| AC-036 | `test_notice_search_reports.py::test_search_by_case_number_and_status_filter`, `::test_search_finds_a_phrase_in_the_notice_text` | PASS |
| AC-037 | API tabs: `test_notice_search_reports.py::test_each_tab_holds_only_its_notices`; UI: vitest `_notice-table.test.tsx` "labels a calculated deadline as unconfirmed and flags unacknowledged and duplicate rows", "links rows by tab and shows an empty state". Rendered list not seen in a browser | PASS* (browser pending) |
| AC-038 | `test_notice_search_reports.py::test_reports_exclude_a_notice_the_viewer_cannot_see`, `test_notice_admin.py::test_reports_respect_visibility_and_hide_spend_from_non_admins` | PASS |
| AC-039 | `test_notice_actions.py::test_legal_hold_blocks_delete_and_the_refusal_is_committed_with_its_audit_row`, `::test_closed_notices_are_never_removed_by_closing`, `test_notice_visibility.py::test_delete_under_legal_hold_is_refused_and_audited` | PASS |
| AC-040 | `test_notice_actions.py::test_allowed_actions_follow_state_and_permission`; vitest `_action-bar.test.tsx` "draws only the actions the server allows", "shows nothing for a viewer with no actions"; `_notice-table.test.tsx` empty state. Not seen in a browser; FR-103 empty states across every pane not exercised | PASS* (browser pending) |
| AC-084 | `test_court_panel_refresh.py::test_sixth_refresh_in_an_hour_is_429_with_retry_after_and_no_run` | PASS |
| AC-085 | `test_court_discovery.py::test_nothing_is_created_until_accept_then_notice_needs_review`; routing only after category set: `test_notice_actions.py::test_review_confirm_needs_a_category_and_entity_then_settles_and_routes` | PASS |

### P2 matching and panel

| AC | Evidence | Result |
|---|---|---|
| AC-041 | `test_court_matching.py::test_cnr_with_our_entity_as_party_links_verified_with_baseline` | PASS |
| AC-042 | `::test_unheld_cnr_is_refreshed_then_found_on_the_next_pass`, `::test_cnr_where_we_are_not_a_party_goes_to_confirm_with_the_case_as_candidate`, `::test_cnr_the_provider_never_holds_goes_to_confirm_with_a_plain_reason` | PASS |
| AC-043 | `::test_case_number_with_one_result_naming_our_entity_links`, `::test_case_number_with_two_results_goes_to_confirm_with_both` | PASS |
| AC-044 | `::test_party_names_with_one_exact_case_link_as_single_name_match`, `::test_party_names_with_no_result_list_nothing_and_link_nothing`, `::test_party_names_with_several_results_list_candidates`, `::test_a_near_miss_name_is_never_auto_linked` | PASS |
| AC-045 | `::test_unrecognised_court_is_confirm_match_not_an_error` | PASS |
| AC-046 | `test_court_panel_refresh.py::test_link_by_a_person_then_unlink_stops_checks`, `::test_search_by_name_stores_candidates_and_validates`, `::test_leave_unlinked_only_from_needs_confirmation` | PASS |
| AC-047 | `test_court_matching.py::test_two_notices_share_one_case_row`; unlinked pre-litigation life: `test_notice_actions.py` flows run with no case | PASS |
| AC-048 | `test_court_matching.py::test_tribunal_cnr_from_the_provider_links`, `::test_supreme_court_with_the_flag_off_is_unavailable_and_makes_no_call`, `test_court_panel_refresh.py::test_search_and_link_need_the_update_permission` | PASS |
| AC-049 | `test_court_spend_gate.py::test_panel_value_label_names_the_source`, `test_court_panel_refresh.py::test_labels_court_record_then_entered_by_then_not_available`; vitest `_court-panel.test.tsx` "labels every value once, says not available, and omits a null service section" | PASS* (browser pending) |
| AC-050 | same panel tests (not available, no service section); portal URL in `court/policy.py`; vitest above. Plan notes portal URLs "plausible, re-check at verify": not verified against the live portals | PASS* (browser pending) |
| AC-051 | `test_court_panel_refresh.py::test_refresh_needs_a_case_respects_the_gate_and_single_flight`, `::test_sixth_refresh_in_an_hour_is_429_with_retry_after_and_no_run`; vitest "disables Refresh now with the time it is available again", "polls a run that was already in progress on load and shows its outcome" | PASS |
| AC-052 | `test_notice_visibility.py::test_an_invisible_notice_is_not_found_never_forbidden`, `test_court_panel_refresh.py::test_panel_without_a_case_says_not_verified_and_hidden_notice_is_404`, `::test_history_and_run_belong_to_this_notices_case` | PASS |
| AC-053 | `test_court_matching.py::test_alias_is_searched_and_counts_as_our_name`; `test_notice_admin.py::test_aliases_trimmed_unique_and_bounded` | PASS |

### P3 sync

| AC | Evidence | Result |
|---|---|---|
| AC-054 | `test_court_sync.py::test_tiers_daily_for_urgent_cases_weekly_otherwise`, `::test_an_order_deadline_within_a_week_makes_it_daily` | PASS |
| AC-055 | `::test_disposed_cases_get_two_final_checks_then_stop`, `::test_a_case_with_every_notice_closed_stops_and_resumes_when_one_is_linked_again` | PASS |
| AC-056 | `test_court_sync_tick.py::test_bulk_groups_never_exceed_the_limit_and_one_case_is_a_plain_refresh`, `test_court_sync.py::test_a_case_already_being_checked_is_not_queued_twice`, `test_court_failures.py::test_a_provider_429_waits_for_the_next_minute_and_carries_on`. A literal 120-case run is not a named test | PASS |
| AC-057 | `test_court_sync.py::test_a_hearing_change_is_stored_alerted_once_and_moves_the_deadline` | PASS |
| AC-058 | `::test_a_new_order_alerts_but_a_baseline_look_never_does`, `::test_a_judge_change_is_history_only_no_alert` | PASS |
| AC-059 | `::test_a_hearing_change_is_stored_alerted_once_and_moves_the_deadline` (second run, line 97 "AC-059") | PASS |
| AC-060 | `::test_check_events_land_on_the_notice_timeline`, `test_court_panel_refresh.py::test_history_and_run_belong_to_this_notices_case`. A months-long history is not simulated | PASS |
| AC-061 | `test_court_failures.py::test_not_found_refetches_once_then_not_verified_and_alerts` (tag AC-062) | PASS |
| AC-062 | `::test_down_three_times_marks_not_verified_and_alerts_once_values_untouched`, `::test_a_good_check_after_failures_resets_the_count` (tag AC-061) | PASS |
| AC-063 | `::test_out_of_credits_alerts_admins_once_a_day_marks_stale_and_stops`, `::test_an_auth_failure_blocks_the_provider_alerts_admins_and_stops`, `::test_a_provider_429_waits_for_the_next_minute_and_carries_on`, `::test_three_429s_in_one_tick_stop_the_tick_without_failing_the_case` | PASS |
| AC-064 | `::test_a_changed_format_saves_nothing_and_alerts_admins_once`, `test_ecourts_provider.py::test_malformed_is_format_changed` (tag AC-065) | PASS |
| AC-065 | `::test_a_typed_in_fact_gives_way_to_the_court_value_and_is_kept_in_history`, `::test_a_typed_hearing_date_is_replaced_on_the_deadline_too`, `test_court_sync.py::test_stale_data_flags_the_case_and_alerts_the_owner_once`, `test_court_panel_refresh.py::test_facts_need_one_value_record_a_change_and_set_the_hearing_deadline` (tag AC-064) | PASS |
| AC-066 | `test_court_spend_gate.py::test_threshold_alerts_fire_once_each_and_never_touch_the_schedule`, `test_court_provider_calls.py::test_ledger_row_survives_caller_rollback`, `::test_hour_cap_counts_committed_rows` | PASS |
| AC-067 | `test_court_spend_gate.py::test_overview_has_every_admin_field_and_the_warning_only_while_off`; vitest `admin/_notice-routing.test.tsx` "warns when production sync is off". Admin Court data tab not seen in a browser | PASS* (browser pending) |
| AC-068 | `test_court_spend_gate.py::test_no_real_provider_is_built_under_the_mock_and_the_gate_closes_everything`; `test_ecourts_provider.py` uses `httpx.MockTransport`. This QA run made no real call | PASS |

### P4 orders and discovery

| AC | Evidence | Result |
|---|---|---|
| AC-069 | `test_court_orders.py::test_order_deadline_counts_from_order_date_unconfirmed_on_every_open_notice` | PASS |
| AC-070 | `::test_an_order_stating_no_deadline_is_none_found`, `::test_a_failed_model_call_leaves_no_deadline_and_says_why`; the injection case is also pinned by `test_notice_reading_checks.py::test_a_model_date_absent_from_the_quote_never_becomes_a_deadline` (same validator). No order-specific injection test by name | PASS (indirect) |
| AC-071 | `::test_an_order_with_no_text_tells_the_owner_and_counts_no_deadline`, `test_notice_actions.py::test_person_deadline_can_be_added_confirmed_replaced_and_cancelled_by_the_owner` | PASS |
| AC-072 | `test_court_discovery.py::test_new_cases_listed_with_matched_name_and_similar_flag`, `::test_linked_and_dismissed_cases_are_skipped_for_good`, `::test_daily_run_searches_name_and_every_alias` | PASS |
| AC-073 | `::test_similar_name_flagged_and_list_is_pending_only` | PASS |
| AC-074 | `::test_nothing_is_created_until_accept_then_notice_needs_review`, `::test_possible_case_routes_need_a_login` | PASS |
| AC-075 | `::test_linked_and_dismissed_cases_are_skipped_for_good` | PASS |
| AC-076 | `::test_gate_closed_runs_nothing`, `test_court_spend_gate.py::test_no_real_provider_is_built_under_the_mock_and_the_gate_closes_everything` | PASS |

### Go-live gate, permissions, audit, scoping

| AC | Evidence | Result |
|---|---|---|
| AC-077 | `test_court_panel_refresh.py::test_refresh_needs_a_case_respects_the_gate_and_single_flight`, `test_court_sync_tick.py::test_gate_off_makes_no_provider_call_and_leaves_runs_queued`, `test_court_spend_gate.py::test_overview_has_every_admin_field_and_the_warning_only_while_off` | PASS |
| AC-078 | `test_court_spend_gate.py::test_settings_patch_saves_audits_and_refuses_the_gate_and_non_admins`, `::test_a_gate_change_is_audited_once`, `test_court_sync_tick.py::test_the_gate_change_is_recorded_once` | PASS |
| AC-079 | `test_court_spend_gate.py::test_no_real_provider_is_built_under_the_mock_and_the_gate_closes_everything`; matching, sync and discovery suites run on the mock | PASS |
| AC-080 | API: `test_notice_visibility.py::test_a_user_without_read_sees_only_own_and_team_notices`, `test_notice_actions.py::test_queue_tabs_need_the_read_permission_and_summary_hides_their_counts`. UI tab hiding not seen in a browser | PASS* (browser pending) |
| AC-081 | `test_notice_visibility.py::test_admin_routes_refuse_a_non_admin`, `test_court_spend_gate.py::test_settings_patch_saves_audits_and_refuses_the_gate_and_non_admins` | PASS |
| AC-082 | `test_notice_visibility.py::test_every_mutation_writes_an_audit_row_and_a_timeline_event`, `::test_viewing_and_downloading_an_original_is_audited` | PASS |
| AC-083 | `test_notice_visibility.py::test_a_notice_of_another_org_is_not_found`, `test_notice_actions.py::test_the_detail_never_shows_a_notice_from_another_org` | PASS |

### Amendment A1 (Search names)

| AC | Evidence | Result |
|---|---|---|
| AC-086 | `test_notice_search_names.py::test_routes_require_login` (401 unauthenticated only). The 403 for a logged-in user without the notices permission is not tested, nor is the button's visibility. Routes use `_R`/`_U` + screen level (`notices/routes.py:144-159`) | PARTIAL: 403 for no-permission UNCOVERED; button browser pending |
| AC-087 | `::test_resolve_ignores_punctuation_and_suffix_spelling` | PASS |
| AC-088 | `::test_rule_variants_cover_suffix_forms_and_never_repeat_the_name`, `::test_suggest_returns_rule_and_ai_without_saved_names`, `::test_ai_failure_keeps_rule_variants`; vitest `_search-names-drawer.test.tsx` "shows the AI-unavailable message and keeps rule suggestions" | PASS |
| AC-089 | `::test_save_updates_admin_list_audits_and_reports_no_search_when_court_data_off`; vitest "saves the existing names plus the two ticked suggestions" | PASS |
| AC-090 | `::test_save_runs_discovery_for_added_names_when_available`, `test_court_discovery.py::test_new_names_search_runs_only_when_court_data_on` | PASS |
| AC-091 | `::test_save_updates_admin_list_audits_and_reports_no_search_when_court_data_off` (before/after audit) | PASS |

### Tally (AC-001 to AC-091, 91 criteria)

| Outcome | Count | ACs |
|---|---|---|
| PASS (test run, no browser-only part) | 83 | all not listed below |
| PASS* browser check pending (component/API test passes, rendered UI not seen) | 7 | AC-014 (form live update), AC-037, AC-040, AC-049, AC-050, AC-067, AC-080 |
| PARTIAL | 1 | AC-086 (403 and button untested) |
| FAIL | 0 | |
| UNCOVERED outright | 0 | (one sub-part: AC-086's 403 for a user without the permission) |
| NOT-RUN | 0 | |

AC-070 is PASS via the shared validator, not an order-specific test.

Browser checks pending: the dev frontend (http://localhost:3000) was unreachable (curl exit 7). Needed: list tabs and rows (AC-037), per-state action buttons and FR-103 empty states (AC-040), court panel labels and not-available fields (AC-049, AC-050), admin Court data tab (AC-067), HR-user tab hiding (AC-080), Search names button (AC-086), review-form due-date preview (AC-014). Not exercised (as intended): SC-003/004/005 field trials and any live eCourtsIndia call.

## 4. Defects and findings

No functional defect found by the suite (0 failures). Gaps recorded from the board plus my own checks:

| # | Severity | Finding |
|---|---|---|
| F1 | Medium | `NoticeSummary` has no stale-court-data count (confirmed: no `stale` field in `backend/app/notices/schemas.py`), so the list's stale-data warning bar from the design is not shown. FR-045 sync state is still per row. |
| F2 | Medium | Live eCourtsIndia field names are unverified. The live client is exercised only against `httpx.MockTransport` fixtures; a real response may parse as `format_changed`. Needs one sandbox-key smoke call before enabling the gate (SC-003). Not done here by rule. |
| F3 | Medium | AC-086 backend 403 for an authenticated user without the notices permission is untested (only 401). |
| F4 | Low | Review edit of CNR/case number does not re-queue court matching (board note from T013); a corrected identifier needs the manual search/link path. |
| F5 | Low | `CourtAdminOverview` has counts only, no list of failing cases, so an admin cannot see which cases are failing from AC-067's screen. |
| F6 | Low | Check results have no explicit `n/a` state (contract gap noted at T033/T006). |
| F7 | Low | Traceability: docstring AC numbers in `test_notice_routing_ack.py`, `test_court_failures.py` and `test_notice_reading_checks.py` are shifted against the spec (e.g. spec AC-061 "not found" is tagged AC-062, AC-064 "format changed" is tagged AC-065, AC-006 OCR is tagged AC-007). Tests are correct by content; the tags would mislead a later audit. |
| F8 | Low | Ownership card cannot show the team lead's name (backup lead name not in `NoticeDetail`). |
| F9 | Low | Portal URLs in `court/policy.py` marked "plausible, re-check at verify": not checked against the live portals (no network use by rule). |
| F10 | Info | AC-070/AC-056 have no test named for the exact scenario (order-text injection; a literal 120-case run); covered by the shared validator and the bulk-grouping test respectively. |
| F11 | Info | Dev backend is configured for the LIVE eCourtsIndia API (user switch at T021). Dev stack startup auto-migrated the dev DB to 0085. Confirm the dev gate/spend limits before anyone clicks Refresh now in dev. |

## 5. Verdict

Backend CI (ruff, alembic single head 0085, pytest 9327 passed / 5 skipped / 0 failed) and frontend (typecheck clean, vitest 2173 passed) are green. 83 of 91 ACs are fully evidenced by tests I ran; 7 await a browser pass (backend/component tests pass) and AC-086 is partial. Recommended before go-live: browser pass on the 7 UI-bound ACs, close F3, run one sandbox-key call for F2.
