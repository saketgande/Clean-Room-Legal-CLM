// Types mirroring the FastAPI backend schemas (/api/v1).

export type ID = string;
export type ISODate = string;
export type ISODateTime = string;

// ---------------------------------------------------------------------------
// Auth / users / org
// ---------------------------------------------------------------------------

export type UserStatus =
  | "pending_approval"
  | "active"
  | "rejected"
  | "suspended"
  | "deactivated";

export interface UserResponse {
  id: ID;
  org_id: ID;
  email: string;
  full_name: string;
  status: UserStatus;
  roles: string[];
  active_role_id: ID | null;
  active_role_name: string | null;
  clearance: string;
  permissions: string[];
}

// ---- Legal Intake ---------------------------------------------------------
export type IntakeStatus =
  | "open" | "escalated" | "approved" | "closed";
export type IntakeSlaPosture = "on_track" | "at_risk" | "overdue";

export interface IntakeWorkflowStep {
  label: string; stage: string; done: boolean; active: boolean;
}
/** One of our own companies — the contracting entity on an agreement. */
export interface LegalEntity {
  id: ID; name: string; jurisdiction: string | null; registered_address: string | null;
  authorised_signatory: string | null; active: boolean; source: string; external_ref: string | null;
  created_at: string; updated_at: string; aliases: string[];
}
/** The other side of an agreement. */
export interface Counterparty {
  id: ID; name: string; jurisdiction: string | null; address: string | null; contact_email: string | null;
  active: boolean; source: string; external_ref: string | null; created_at: string; updated_at: string;
}
/** A request form's questions as the server validates them (agreement_forms.json). */
export interface RequestFormRule {
  field: string; in: string[];
  /** The rule matches when the answer is none of `in` (an unanswered question matches). */
  not?: boolean;
}
export interface RequestFormColumn {
  key: string;
  label: string;
  kind: "text" | "date" | "percent";
  max_length?: number;
  unique?: boolean;
  no_blanks?: boolean;
  /** Date columns: the two date questions of the same form the date must fall between, both included. */
  within?: [string, string];
  /** Date columns with `within`: only the start bound applies while the end answer is not a day. */
  open_end?: boolean;
  /** Percent columns: what the column must add up to across the rows. */
  total?: number;
  /** The column applies only when every rule matches the form's answers (same shape as a question's `show`). */
  show?: RequestFormRule[];
  /** Text columns: a cell equal to this (ignoring case and extra spaces) is refused. */
  outside?: string;
  /** Text columns: while `when` matches the form's answers, the cell must equal `value` (ignoring case and extra spaces). */
  must_be?: { value: string; when: RequestFormRule };
}
export interface RequestFormField {
  key: string; label: string;
  kind: "text" | "email" | "textarea" | "select" | "multiselect" | "date" | "number" | "rows";
  required: boolean; options?: string[]; show?: RequestFormRule[];
  /** Options that replace `options` when every rule matches; first match wins. */
  options_when?: { when: RequestFormRule[]; options: string[] }[];
  /** A date that must not come before the date answered under this key (an end date against its start date). */
  not_before?: string;
  /** Text answers: refused when they hold a blank bracket such as "[TBD]". */
  no_blanks?: boolean;
  /** Number answers: must be more than this. */
  min_exclusive?: number;
  /** Text answers: at most this many characters after tidying. */
  max_length?: number;
  /** Number answers: at most this many decimal places. */
  max_decimals?: number;
  /** This question's own rules apply only when every rule matches. */
  rules_when?: RequestFormRule[];
  /** The template fields built from this answer (the request page shows these questions). */
  fills?: string[];
  /** Server-side update rules (older requests); the wizard ignores them. */
  older_may_lack?: boolean;
  legacy_single?: boolean;
  /** `rows` questions only. */
  columns?: RequestFormColumn[];
  min_rows?: number;
  max_rows?: number;
  /** `rows` questions: [singular, plural] for "Add a …" and the cap; default ["deliverable", "deliverables"]. */
  item?: [string, string];
  /** `rows` questions: read-only reference prefix; default "D"; "" shows plain numbers. */
  ref_prefix?: string;
  /** `rows` questions: the key older requests kept a free-text answer under, and that question's label. */
  legacy_key?: string;
  legacy_label?: string;
}
export interface RequestFormDef { key: string; name: string; fields: RequestFormField[] }
/** One row of a table question, by column key. Every cell is text (a stored share reads "40.00"). */
export type FormRow = Record<string, string>;
/** Any answer the wizard holds. */
export type FormValue = string | string[] | FormRow[];
/** A half-filled agreement-wizard form saved with "Save as Draft". */
export interface IntakeDraft {
  id: ID; form_key: string; title: string | null; values: Record<string, FormValue>;
  parent_contract_id: ID | null; page_index: number; visited: number;
  summary_box?: SummaryBoxState | null;
  created_at: string; updated_at: string;
}
/** One answer an extra instruction disagrees with (FR-18/27). Rendered "This differs from your answer: {answer}". */
export interface SummaryDiffers {
  key: string;
  label: string;
  answer: string;                 // the current answer as text, or "no answer"
}
/** An extra instruction for Legal, in the requester's own words (FR-25..27). */
export interface ExtraInstruction {
  text: string;
  differs: SummaryDiffers[];      // [] → no note
}
/** An "Update the answer?" offer the requester accepted (FR-17/20) — for the filing record only. */
export interface AcceptedChange {
  key: string;
  label: string;
  old: string | string[] | null;
  new: string | string[] | null;
}
/** An open offer under a line of the editable box. */
export interface SummaryOffer {
  id: string;                     // `${line}:${keys.join("+")}`
  line: string;                   // SummaryLine.id it came from
  kind: "update" | "clear";
  keys: string[];                 // the questions it changes (money: ["value","currency"])
  label: string;                  // "Governing law"
  oldText: string;                // "India"
  newText: string;                // "England and Wales"
  patch: Record<string, FormValue>;   // applied with the wizard's own `set` on accept
}
/** What the requester typed over one generated line, and what checking it found. */
export interface SummaryEdit {
  text: string;                   // their line as typed ("" = deleted)
  base: string;                   // the generated line when they started editing
  check: { templateMatched: boolean; differs: SummaryDiffers[]; declined: string[] } | null;  // null = not checked yet
}
/** The box's whole state: kept in the wizard, saved in drafts (summary_box), finalised on filing. */
export interface SummaryBoxState {
  edits: Record<string, SummaryEdit>;   // by SummaryLine.id
  offers: SummaryOffer[];
  instructions: ExtraInstruction[];
  accepted: AcceptedChange[];
  pending: string;                      // the "Anything else for Legal?" box, not yet added
}
/** Sent inside POST /intake/requests as `summary`. */
export interface RequestSummaryFiling {
  text: string | null;
  instructions: ExtraInstruction[];
  accepted: AcceptedChange[];
}
/** GET /intake/requests/{id}/summary */
export interface RequestSummary {
  text: string | null;
  at: string | null;
  by_name: string | null;
  instructions: ExtraInstruction[];
}
export interface IntakeRequest {
  id: ID; ref: string; source: string;
  requester_user_id: ID; requester_name: string | null; department: string | null;
  type_label: string; subject: string | null; description: string;
  counterparty_id?: ID | null; legal_entity_id?: ID | null;
  field_values: Record<string, unknown> | null;
  /** Server-decided document "Approve & draft" would produce (null = not draftable). */
  draftable_doc_type?: string | null;
  draftable_doc_label?: string | null;
  priority: "Critical" | "High" | "Medium" | "Low";
  status: IntakeStatus; stage: string; work_status: string | null;
  assigned_to_user_id: ID | null; assigned_to_label: string | null;
  approval_gate_user_id: ID | null;
  sla_hours: number; sla_status: IntakeSlaPosture; sla_pct: number;
  submitted_at: string | null; closed_at: string | null;
  triaged_by_user_id: ID | null; triage_action: string | null;
  ai_triage: Record<string, unknown> | null;
  screening?: Record<string, unknown> | null;
  parties?: IntakeParty[];
  handoff_holder: string | null; handoff_user_id: ID | null;
  contract_id: ID | null; contract_title?: string | null;
  /** The contract's lifecycle stage (null when there is none or this viewer may not open it). */
  contract_stage?: string | null;
  workflow: IntakeWorkflowStep[]; created_at: string | null;
  /** True when the request was filed with an API key (an external agent). */
  filed_by_agent?: boolean;
  /** The agent identity's registered name (User.full_name, else email); null unless filed_by_agent. */
  filed_by_agent_name?: string | null;
}
/** POST /intake/requests response: the request plus whether it was a repeat of an earlier filing. */
export interface IntakeRequestCreateResult extends IntakeRequest {
  idempotent_repeat: boolean;
}
// Workflow Router agent output — lives on ai_triage.flow_suggestion.
export interface WorkflowSuggestion {
  flow_id: string | null;
  flow_name: string | null;
  confidence: number;
  reasoning: string;
  alternatives: { flow_id: string; flow_name: string; why: string }[];
  needs_human: boolean;
  source: "llm" | "deterministic" | "degraded";
  steps?: string[];
}
// Litigation Intake Agent output — lives on ai_triage.litigation_assessment.
export interface LitigationAssessment {
  matter_type: string;
  statutory_deadlines: { what: string; date?: string; source?: string }[];
  legal_hold_required: boolean;
  outside_counsel_likely: boolean;
  settlement_posture: string;
  key_parties: string[];
  summary: string;
}
export interface IntakeApprovalPreview {
  workflow: { id: ID; name: string } | null;
  approvers: { step_name: string; approver: string; kind: "person" | "team" | "role"; mode: "any" | "all"; members: number | null }[];
  our_signatory: string | null; our_entity: string | null; counterparty_contact: string | null;
}
export interface IntakeApprovalRung {
  approval_request_id: ID | null; step_order: number; status: string;
  approver_label: string; due_at: string | null;
  mode?: "any" | "all"; approvals?: number; needed?: number;
  requirement_id?: ID | null;       // NEW — set iff this rung is a chain requirement
  chain_instance_id?: ID | null;    // NEW — the pair approvalChainsApi.decide needs
  explanation?: string | null;      // NEW — FR-7 text, null for a base requirement
  blocked?: boolean;                // NEW — mirrors requirement.is_unfulfillable (FR-19)
  can_decide: boolean;
  decisions: ApprovalDecisionEntry[];
}
export interface IntakeTask {
  id: ID; request_id: ID; title: string; description: string | null;
  assignee_user_id: ID | null; assignee_label: string | null;
  status: "open" | "in_progress" | "blocked" | "done"; sort_order: number; effort_minutes: number;
}
export interface IntakeHandoff {
  id: ID; from_holder: string | null; to_holder: string; to_user_id: ID | null;
  to_label: string | null; reason: string | null; actor_type: string; created_at: string | null;
}
export interface IntakeAssignee { id: ID; name: string; email: string; }
export interface IntakeMyWork {
  awaiting_review: IntakeRequest[];
  my_tickets: IntakeRequest[];
  my_tasks: IntakeTask[];
}
export interface IntakeSlaLeg {
  holder: string; holder_user_id: ID | null; holder_label: string;
  start_ts: number; end_ts: number; elapsed_ms: number; pct_of_sla: number;
  breached_during_leg: boolean; active?: boolean;
}
export interface IntakeSlaLegs {
  legs: IntakeSlaLeg[]; sla_ms: number; breach_ts: number; total_elapsed_ms: number;
  breached: boolean; closed: boolean; paused: boolean;
}
export interface IntakeSlaOps {
  generated_at: string; open_total: number; open: number; escalated: number;
  on_track: number; at_risk: number; overdue: number; paused: number;
  avg_elapsed_pct: number; breaches_7d: number;
  by_holder: { agent: number; human: number; queue: number };
  oldest_open: string | null;
  workload: { user_id: ID; name: string | null; open: number; overdue: number }[];
}
export interface IntakeTeamMember {
  id?: ID; user_id: ID; name?: string; capacity: number; active: boolean; open_count?: number;
  /** Approval authority in plain words (Admin → Authority); absent when no policy exists. */
  approve_limit?: string | null;
  is_lead?: boolean;
}
export interface IntakeTeam {
  id: ID; key: string; name: string; description: string | null; active: boolean;
  strategy: "least_loaded" | "round_robin"; overflow_team_id: ID | null;
  overflow_team_name: string | null; sort_order: number;
  is_default_intake: boolean; used_in: { where: string; kind: string | null; stage?: LifecycleStage | null }[];
  expertise: string[]; departments: string[]; members: IntakeTeamMember[];
}

export interface RoleResponse {
  id: ID;
  name: string;
  description: string | null;
  is_builtin: boolean;
  permissions: string[];
  user_count: number;
  allows_hierarchy_rollup: boolean;
}

export interface PermissionInfo {
  value: string;
  group: string;
  description: string | null;
}

export interface GrantResponse {
  id: ID;
  principal_type: string;
  principal_id: string;
  principal_label: string;
  resource_type: string;
  resource_id: string;
  access_level: string;
  note: string | null;
  valid_until: string | null;
  revoked_at: string | null;
  active: boolean;
  created_at: string | null;
}

export interface WallPrincipal {
  id?: ID;
  principal_type: "user" | "role";
  principal_id: string;
  principal_label?: string;
}

export interface WallResponse {
  id: ID;
  name: string;
  reason: string | null;
  scope_type: "contract";
  scope_id: string;
  scope_label: string | null;
  active: boolean;
  principals: WallPrincipal[];
  created_at: string | null;
}

export interface AuthorityGrantResponse {
  id: ID;
  principal_type: "user" | "role";
  principal_id: string;
  principal_label: string;
  action: "contract:approve" | "contract:sign";
  max_value: number | null;
  currency: string | null;
  allowed_contract_types: string[];
  allowed_jurisdictions: string[];
  max_risk_band: string | null;
  delegated_by_user_id: string | null;
  delegated_by_label: string | null;
  note: string | null;
  valid_until: string | null;
  revoked_at: string | null;
  active: boolean;
  created_at: string | null;
}

export interface TokenResponse {
  access_token: string;
  // Backend only returns refresh_token in the body when
  // EXPOSE_REFRESH_TOKEN_IN_BODY is true (legacy clients). Default in prod
  // is HttpOnly cookie only — the field is null/absent.
  refresh_token?: string | null;
  token_type: string;
  user_id: ID;
  org_id: ID;
}

export interface RegistrationResponse {
  status: string;
  message: string;
  user: UserResponse | null;
}

export interface OrganizationResponse {
  id: ID;
  name: string;
  slug: string;
  allowed_domains: string[];
  default_role_name: string;
}

export interface UserInvitationResponse {
  id: ID;
  email: string;
  role_name: string;
  expires_at: ISODateTime;
  accepted_at: ISODateTime | null;
  revoked_at: ISODateTime | null;
  token: string | null;
  email_sent?: boolean | null;
}

// ---------------------------------------------------------------------------
// Contracts
// ---------------------------------------------------------------------------

export type ContractLifecycleStage =
  | "intake"
  | "drafting"
  | "review"
  | "approval"
  | "signature"
  | "active"
  | "closed";

export interface ReviewChecklistItem {
  key: string;
  label: string;
  status: "done" | "todo" | "blocked" | "in_progress";
  count: number;
  detail: string | null;
}

export interface ContractDeviation {
  id: ID;
  playbook_run_id: ID;
  playbook_rule_id: ID | null;
  contract_id: ID;
  severity: string;
  clause_type: string;
  issue: string;
  suggested_fix: string | null;
  citation: Record<string, unknown> | null;
  status: string;
}

/** One version of a contract with what was reviewed and decided on it (GET /contracts/{id}/review-history). */
export interface ReviewHistoryVersion {
  version_id: ID; version_number: number; source: string; created_at: ISODateTime; is_current: boolean;
  reviews: {
    id: ID; status: string; created_at: ISODateTime;
    findings: { id: ID; severity: string; clause_type: string | null; issue: string; status: string;
      decision: string | null; rationale: string | null; decided_by: string | null; decided_at: ISODateTime | null }[];
  }[];
  edits: { id: ID; edit_type: string; status: string; original_text: string | null; replacement_text: string | null; rationale: string | null }[];
}

/** A requested AI review that has not finished (the server's contracts.auto_review.review_state). */
export interface AutoReviewState {
  state: "running" | "interrupted";
  /** Why it counts as interrupted: "failed" | "stalled" | "no_job". */
  reason: string | null;
  /** When the attempt began. */
  since: string | null;
  job_id: ID | null;
  /** "accepted_edits" when this re-checks text the person just changed by accepting suggestions: it lists findings but writes no changes. */
  after?: string | null;
}

export interface ReviewRetryResponse {
  /** "queued" | "already_running" | "not_needed" | "no_playbook" */
  status: "queued" | "already_running" | "not_needed" | "no_playbook";
  job_id: ID | null;
  /** The contract's workflow was waiting on this review and was set going again. */
  workflow_resumed: boolean;
}

export interface ReviewStatusResponse {
  contract_id: ID;
  lifecycle_stage: ContractLifecycleStage;
  ai_reviewed: boolean;
  open_issues: number;
  high_severity_issues: number;
  pending_redlines: number;
  open_comments: number;
  /** Fill-in blanks still in the contract text. Advice before approval; sending for signature is refused while any remain. */
  blanks?: string[];
  /** Where approval stands for the version on screen. "changed": approved once, edited since, so this version was never approved. */
  version_approval?: "none" | "approved" | "pending" | "rejected" | "changed";
  counterparty_active: boolean;
  ready_for_approval: boolean;
  next_step: string;
  next_action:
    | "run_ai"
    | "move_to_drafting"
    | "move_to_review"
    | "resolve_issues"
    | "resolve_redlines"
    | "resolve_comments"
    | "submit_approval"
    | null;
  checklist: ReviewChecklistItem[];
  // The newest playbook run (null = never reviewed). "Reviewed" only means an AI run
  // that succeeded on the current version; a keyword scan is source "keyword".
  last_review?: {
    status: string;
    source: "ai" | "keyword";
    contract_version_id: ID;
    // That version's text is the current version's (a signed copy, a no-op save).
    on_current_text?: boolean;
  } | null;
  // A review that was asked for and has not finished; null/absent when none is pending.
  auto_review?: AutoReviewState | null;
}

export interface ContractComment {
  id: ID;
  contract_id: ID;
  contract_version_id: ID | null;
  parent_comment_id: ID | null;
  visibility: "internal" | "shared";
  author_kind: "user" | "counterparty";
  author_user_id: ID | null;
  author_name: string;
  body: string;
  anchor: Record<string, unknown> | null;
  mentioned_user_ids: ID[];
  resolved: boolean;
  resolved_at: ISODateTime | null;
  created_at: ISODateTime;
}

// Public (counterparty) external-share view — no account required.
export interface ExternalShareView {
  contract_id: ID;
  contract_version_id: ID | null;
  title: string;
  filename: string | null;
  access_mode: string;
  download_allowed: boolean;
  text_excerpt: string | null;
  text_truncated: boolean;
  can_submit?: boolean;
  expires_at?: ISODateTime | null;
}

export interface CounterpartyState {
  state: "not_sent" | "sent" | "submitted" | "expired";
  recipient_email: string | null;
  sent_at: string | null;
  expires_at: ISODateTime | null;
  submitted_at: ISODateTime | null;
  suggested_email: string | null;
  expiry_days: number;
  comments: ExternalComment[];
}

export interface ExternalComment {
  id: ID;
  author_name: string;
  author_kind: "user" | "counterparty";
  body: string;
  resolved: boolean;
  created_at: ISODateTime;
}

export interface ContractParty {
  id: ID;
  contract_id: ID;
  name: string;
  party_type: string | null;
  contact_email: string | null;
}

export interface CounterpartyOption {
  name: string;
  contact_email: string | null;
}

// A selectable signature recipient (a contract party or an org user).
export interface SignerOption {
  name: string;
  email: string;
  kind: "party" | "user";
}

export interface PlaybookRecommendation {
  clause_type: string;
  rule_id: string | null;
  change_summary: string;
  proposed_preferred_position: string | null;
  proposed_fallback_position: string | null;
  proposed_negotiation_guidance: string | null;
  rationale: string;
  risk_direction: "more_protected" | "less_protected" | "neutral";
  confidence: "high" | "medium" | "low";
}

export interface PlaybookInsightsStat {
  clause_type: string;
  total: number;
  concessions: number;
  held: number;
}

export interface PlaybookInsights {
  ready: boolean;
  decided_count: number;
  min_required: number;
  stats: PlaybookInsightsStat[];
  recommendations: PlaybookRecommendation[];
  summary: string | null;
}

export interface PlaybookDraftRule {
  clause_type: string;
  rule_type?: string;
  preferred_position?: string | null;
  fallback_position?: string | null;
  prohibited_language?: string | null;
  required_language?: string | null;
  risk_level?: string | null;
  rationale?: string | null;
  sample_clause?: string | null;
  negotiation_guidance?: string | null;
  approval_required?: boolean;
}

export interface ExtractedDoc {
  filename: string;
  content: string;
  chars: number;
  /** "unreadable" when no text could be read (a scanned PDF, say); see reason. */
  status?: "ok" | "unreadable";
  reason?: string | null;
}

export interface BuildChatResponse {
  reply: string;
  suggested_name: string | null;
  rules: PlaybookDraftRule[];
}

export type RiskLevel = "low" | "medium" | "high" | "critical";

export type ContractVersionSource =
  | "upload"
  | "manual_upload"
  | "assistant_generated"
  | "assistant_edit"
  | "playbook_redline"
  | "counterparty_revision"
  | "approved_clean"
  | "signed"
  | "restored"
  | "template_generated";

/** One unresolved playbook finding behind the band (GET /contracts/{id}/risk). */
export interface RiskDriver {
  deviation_id: ID;
  issue: string;
  /** The severity the band used: a finding from an unverified (needs_review) run is floored at medium. */
  severity: "critical" | "high" | "medium" | "low" | string;
  status: string;
  /** Accepted or waived by a person — the wording stays, so it still counts. */
  conceded: boolean;
}

/** The one risk signal: a band computed from the unresolved findings of the
 *  qualifying playbook review(s) of the current text. "unknown" (or a missing
 *  band, on an old cached row) means nobody has a judgement on this text yet. */
export interface ContractRiskSummary {
  band: "low" | "medium" | "high" | "unknown" | null;
  counts?: { critical: number; high: number; medium: number; low: number };
  drivers?: RiskDriver[];
  /** Why the band is unknown (never reviewed, keyword scan only, text changed…). */
  note?: string | null;
  contract_version_id?: ID | null;
  playbook_id?: ID | null;
  playbook_version_id?: ID | null;
  playbook_run_ids?: ID[];
  computed_at?: string | null;
}

export interface ContractResponse {
  id: ID;
  org_id: ID;
  title: string;
  contract_type: string | null;
  lifecycle_stage: ContractLifecycleStage;
  renewal_due: boolean;
  archived: boolean;
  owner_user_id: ID;
  counterparty_name: string | null;
  jurisdiction: string | null;
  confidentiality: string;
  risk_level: string | null;
  /** Always null since the weighted AI score was retired; the band is the signal. */
  risk_score?: number | null;
  risk_band?: string | null;
  risk_summary?: ContractRiskSummary | null;
  value_amount: number | null;
  currency: string | null;
  effective_date: ISODate | null;
  expiration_date: ISODate | null;
  current_contract_file_id: ID | null;
  current_authoritative_version_id: ID | null;
  metadata_json: Record<string, unknown>;
  type_needed: boolean;
  suggested_type: string | null;
}

export interface ContractUploadResponse {
  contract: ContractResponse;
  contract_file_id: ID;
  contract_version_id: ID;
  text_snapshot_id: ID | null;
  extraction_method: string;
  extraction_quality_score: number;
  queued_jobs: string[];
}

export interface ContractFileResponse {
  id: ID;
  contract_id: ID;
  current_version_id: ID | null;
  file_label: string;
}

export interface ContractVersionResponse {
  id: ID;
  contract_id: ID;
  contract_file_id: ID;
  version_number: number;
  storage_object_id: ID;
  text_snapshot_id: ID | null;
  source: ContractVersionSource;
  change_summary: string | null;
  is_authoritative: boolean;
  created_at: ISODateTime;
}

export interface VersionDiffLine {
  // "gap" is a run of unchanged lines the server left out; its text says how many ("12 unchanged lines").
  type: "context" | "add" | "remove" | "gap";
  text: string;
}

export interface VersionDiffResponse {
  base_version_id: ID;
  base_version_number: number;
  target_version_id: ID;
  target_version_number: number;
  added: number;
  removed: number;
  truncated: boolean;
  lines: VersionDiffLine[];
}

export interface ContractTextSnapshotResponse {
  id: ID;
  contract_id: ID;
  contract_version_id: ID;
  extraction_method: string;
  extraction_quality_score: number;
  ocr_provider: string | null;
  validation_status: string | null;
  text?: string;
}

export interface ContractEditResponse {
  id: ID;
  contract_id: ID;
  contract_version_id: ID;
  edit_type: string;
  status: "proposed" | "accepted" | "rejected";
  original_text: string | null;
  replacement_text: string | null;
  rationale: string | null;
  citation: unknown[] | null;
  /** The playbook issue this change fixes; deciding the change decides the issue. */
  playbook_deviation_id: string | null;
  /** False when the change's wording isn't in the text, so it can only be rejected. */
  locatable: boolean;
  /** A fill-in blank ("[INSERT DATE]") the change would write into the contract. Such a change can only be rejected. */
  blank?: string | null;
}

/** The background job that writes a suggested change for each playbook issue that has none. */
export interface IssueFixJob {
  job_id: ID;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  /** "review": it started by itself when a playbook review finished. "manual": someone asked. */
  trigger: "review" | "manual" | null;
  /** Issues the job took on, and how many it has finished (changes written, or nothing to change, or an error). */
  total: number;
  done: number;
  drafted: number;
  /** The model found no wording to change: an answer, not an error. */
  no_change: number;
  failed: number;
  /** Open issues beyond the job's cap, left for a person to ask for. */
  left_for_later: number;
  /** It stopped before reaching every issue (out of time, or the AI service kept failing). */
  stopped_early: boolean;
  started_at: string | null;
  finished_at: string | null;
}

export interface DraftIssueFixesResponse {
  /** null when every open issue already has a suggested change. */
  job: IssueFixJob | null;
  reason: string | null;
}

export interface ContractShareResponse {
  id: ID;
  contract_id: ID;
  contract_version_id: ID | null;
  access_mode: "view_only" | "download_allowed";
  expires_at: ISODateTime | null;
  revoked_at: ISODateTime | null;
  download_allowed: boolean;
  created_at: ISODateTime;
}

export interface ContractShareCreateResponse {
  share: ContractShareResponse;
  token: string;
}

export interface ContractActivityResponse {
  id: ID;
  event_type: string;
  title: string;
  details: Record<string, unknown> | null;
  request_id: ID | null;
  job_id: ID | null;
  skill_run_id: ID | null;
  assistant_run_id: ID | null;
  ai_call_id: ID | null;
  created_at: ISODateTime;
}

export interface ContractStageHistoryResponse {
  id: ID;
  contract_id: ID;
  from_stage: string | null;
  to_stage: string;
  reason: string | null;
  changed_by_user_id: ID | null;
  changed_at: ISODateTime;
  override_used: boolean;
}

export interface LifecycleOptionsResponse {
  current_stage: ContractLifecycleStage;
  days_in_stage?: number;
  stage_sla_days?: number | null;
  sla_breached?: boolean;
  allowed_transitions: ContractLifecycleStage[];
}

// ---------------------------------------------------------------------------
// Assistant
// ---------------------------------------------------------------------------

export type AssistantSessionType =
  | "general"
  | "contract"
  | "tabular_review";

export interface AssistantSession {
  id: ID;
  org_id: ID;
  session_type: string;
  title: string | null;
  contract_id: ID | null;
  tabular_review_id: ID | null;
  status: "active" | "archived";
  created_by_user_id: ID;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface AssistantContractHandle {
  id: ID;
  session_id: ID;
  contract_id: ID;
  handle: string;
}

export interface Citation {
  type?: string;
  contract_id?: ID;
  text_snapshot_id?: ID;
  start_char?: number;
  end_char?: number;
  excerpt?: string;
  quote?: string;
  label?: string | null;
  validation_status?: "valid" | "invalid" | "needs_review";
  similarity_score?: number | null;
}

export interface AssistantMessage {
  id: ID;
  session_id: ID;
  org_id: ID;
  role: "user" | "assistant";
  content: string;
  citations: Citation[] | null;
  metadata_json: Record<string, unknown>;
  created_at: ISODateTime;
  created_by_user_id: ID | null;
}

export type AssistantRunStatus =
  | "running"
  | "succeeded"
  | "failed"
  | "waiting_confirmation"
  | "interrupted"
  | "cancelled";

/** What a reopened chat needs to know about its latest answer. */
export interface AssistantRunSummary {
  id: ID;
  status: AssistantRunStatus;
  error_message: string | null;
  user_message_id: ID | null;
  has_answer: boolean;
}

export interface AssistantRun {
  id: ID;
  session_id: ID;
  org_id: ID;
  status: AssistantRunStatus;
  user_message_id: ID | null;
  assistant_message_id: ID | null;
  model: string | null;
  current_tool_iteration: number;
  error_message: string | null;
  created_at: ISODateTime;
  completed_at: ISODateTime | null;
}

export type AssistantStreamEventType =
  | "session_started"
  | "message_delta"
  | "tool_started"
  | "tool_finished"
  | "citation"
  | "contract_generated"
  | "tracked_change_created"
  | "confirmation_required"
  | "error"
  | "done";

export interface AssistantStreamEvent {
  type: AssistantStreamEventType;
  data: Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// Workflows
// ---------------------------------------------------------------------------

export interface Prompt {
  id: ID;
  org_id: ID;
  name: string;
  workflow_type: string;
  visibility: string;
  description: string | null;
  definition: Record<string, unknown>;
  created_at: ISODateTime;
  created_by_user_id: ID;
  practice?: string | null;
  is_builtin?: boolean;
  shared_user_ids?: string[] | null;
}

export interface PromptVersion {
  id: ID;
  version_number: number;
  name: string;
  description: string | null;
  definition: Record<string, unknown>;
  visibility: string;
  note: string | null;
  edited_by_user_id: ID | null;
  created_at: ISODateTime | null;
}

export interface PromptUsage {
  run_count: number;
  last_run_at: ISODateTime | null;
  distinct_users: number;
}

// ---------------------------------------------------------------------------
// Flows (workflow engine)
// ---------------------------------------------------------------------------

export type WorkflowStepType =
  | "ai_task"
  | "human_task"
  | "clm_draft"
  | "approval"
  | "signature"
  | "counterparty"
  | "notify";

export interface WorkflowStepCond {
  field: string;
  op: string; // "eq" | "ne"
  value: string;
}
export interface WorkflowStepDef {
  id: ID;
  type: WorkflowStepType;
  name: string;
  config: Record<string, unknown>;
  parallel?: boolean; // runs concurrently with the step(s) above it
  cond?: WorkflowStepCond | null; // "only when" — run this step only if it matches
  stage?: LifecycleStage; // which contract lifecycle stage the step sits under
}

export type LifecycleStage = "intake" | "drafting" | "review" | "approval" | "signature" | "active" | "closed";

/** A lifecycle row that isn't a workflow step: request events, signers,
 * obligations, renewal, expiry (backend app/workflows/lifecycle_rows.py). */
export interface LifecycleRow {
  name: string; kind: string; detail: string; who: string;
  status: "done" | "waiting" | "planned" | "skipped" | "failed"; when: string | null;
  /** Something to offer on this row (the server enforces who may do it; the page hints from the role). */
  action?: LifecycleAction | null;
}

/** "Retry" on a failed obligation extraction, "Re-read" on one that comes from an earlier version. */
export interface LifecycleAction { kind: "extract_obligations"; label: string; contract_id: ID }

export interface Workflow {
  id: ID;
  name: string;
  description: string | null;
  enabled: boolean;
  is_builtin: boolean;
  eval_order: number;
  version: number;
  criteria: {
    match_type?: string | null;
    match_priority?: string | null;
    match_department?: string | null;
    match_keyword?: string | null;
    /** Free text an AI reads when auto-picking a workflow at intake. */
    ai_condition?: string | null;
    /** The agreement type this workflow is for: a form, and for New agreement a
     * kind of agreement. Form requests only ever get a workflow of their type.
     * An entry with `type_label` (and no form) pins requests WITHOUT a form by
     * their request type, e.g. "Legal Question — General". */
    used_for?: { form?: string; agreement_type?: string | null; type_label?: string }[];
    /** "Chosen when": all must hold for a request of that type to get it. */
    conditions?: WorkflowCondition[];
  };
  steps: WorkflowStepDef[];
}

export interface WorkflowCondition {
  field: string;
  op: "is" | "is_not" | "under" | "at_least" | "between" | "within_days";
  value: string | number;
  value2?: number;
  currency?: string;
}

export interface WorkflowRunStep {
  idx: number;
  type: WorkflowStepType;
  name: string;
  status: string;
  assignee_user_id: ID | null;
  assignee_label: string | null;
  team_id: ID | null;
  team_label: string | null;
  /** The team the workflow names for this step, known before it starts. */
  planned_team_label?: string | null;
  /** Approval steps: the authority needed and how many approvers hold it. */
  authority_note?: string | null;
  /** Approval steps still waiting: who the live approval is with and when it is due (read from the approval itself). */
  approval?: { approver_label: string; step_order: number; due_at: string | null; overdue: boolean } | null;
  sla_hours?: number | string | null;
  note: string | null;
  result: Record<string, unknown> | null;
  updated_at: string | null;
  parallel?: boolean;
  cond?: WorkflowStepCond | null;
  stage?: LifecycleStage | null;
}

export interface WorkflowRunComment {
  idx: number | null;
  kind: string;
  text: string;
  actor_id: ID | null;
  actor_name: string;
  at: string;
}

export interface WorkflowRunBriefEntry {
  step: string;
  type: string;
  agent: string;
  summary: string;
  confidence?: number | null;
}

export interface WorkflowRun {
  id: ID;
  request_id: ID;
  flow_id: ID;
  flow_name: string;
  status: "running" | "waiting" | "complete" | "failed" | "cancelled";
  current_index: number;
  contract_id: ID | null;
  error: string | null;
  steps: WorkflowRunStep[];
  comments: WorkflowRunComment[];
  // The multi-agent hand-off trace: what each agent/step established, in order.
  brief?: WorkflowRunBriefEntry[];
  // Set after a rejected approval, until someone replies to it. The next human step is
  // refused without a reply (complete-step takes it as `rework_reply`).
  rework?: { reply_required: true; reason: string } | null;
}

// ---------------------------------------------------------------------------
// Playbooks
// ---------------------------------------------------------------------------

export interface PlaybookResponse {
  id: ID;
  name: string;
  description: string | null;
  status: "draft" | "published" | "archived";
  current_version_id: ID | null;
}

export interface PlaybookVersionResponse {
  id: ID;
  playbook_id: ID;
  version_number: number;
  status: "draft" | "published" | "archived";
  summary: string | null;
  source_metadata: Record<string, unknown> | null;
}

export interface PlaybookRuleResponse {
  id: ID;
  playbook_version_id: ID;
  clause_type: string;
  rule_type: string;
  preferred_position: string | null;
  fallback_position: string | null;
  prohibited_language: string | null;
  required_language: string | null;
  risk_level: RiskLevel;
  rationale: string | null;
  escalation_role: string | null;
  approval_required: boolean;
  sample_clause: string | null;
  negotiation_guidance: string | null;
}

export interface PlaybookRunResponse {
  id: ID;
  playbook_id: ID;
  playbook_version_id: ID;
  contract_id: ID;
  contract_version_id: ID | null;
  status: string;
  validation_status: string | null;
  model_name: string | null;
  error_message: string | null;
  validated_output: Record<string, unknown> | null;
}

export interface PlaybookDeviationResponse {
  id: ID;
  playbook_run_id: ID;
  playbook_rule_id: ID | null;
  contract_id: ID;
  severity: RiskLevel;
  clause_type: string;
  issue: string;
  suggested_fix: string | null;
  citation: Record<string, unknown> | null;
  status: string;
}

export interface PlaybookRunDetailResponse extends PlaybookRunResponse {
  deviations: PlaybookDeviationResponse[];
}

export interface PlaybookDecisionResponse {
  id: ID;
  playbook_deviation_id: ID;
  decision: string;
  rationale: string | null;
  decided_by_user_id: ID;
  created_at: ISODateTime;
}

// ---------------------------------------------------------------------------
// Approvals
// ---------------------------------------------------------------------------

export interface ApprovalRequest {
  id: ID;
  org_id: ID;
  /** Null for an approval on an intake request that has no contract (see intake_request_id). */
  contract_id: ID | null;
  intake_request_id?: ID | null;
  intake_ref?: string | null;
  intake_title?: string | null;
  contract_title?: string | null;
  contract_type?: string | null;
  contract_archived?: boolean;
  contract_version_id: ID | null;
  status: "pending" | "approved" | "rejected" | "cancelled" | "waiting";
  requested_by_user_id: ID;
  approver_user_id: ID | null;
  /** The assigned person's name, sent with the row (the users list is not readable by every approver). */
  approver_user_name?: string | null;
  approver_role: string | null;
  approver_team_id?: ID | null;
  approver_team_name?: string | null;
  step_order?: number;
  mode?: "any" | "all";
  approvals?: number;
  needed?: number;
  reassign?: { kind: "delegate" | "escalate"; from_user_id: ID | null; by_user_id: ID } | null;
  due_at: ISODateTime | null;
  overdue?: boolean;
  metadata_json: Record<string, unknown>;
  created_at: ISODateTime;
  updated_at: ISODateTime;
  // Server-computed: whether the current user may decide this request (covers
  // approver-group membership, which the client can't determine on its own).
  can_decide?: boolean;
}

export interface ApprovalChainStep {
  approval_request_id: ID;
  step_order: number;
  status: "pending" | "approved" | "rejected" | "cancelled" | "waiting";
  approver_label: string;
  due_at: ISODateTime | null;
  overdue: boolean;
  decided_at: ISODateTime | null;
  decided_by: string | null;
  comment: string | null;
}

// Public token-authenticated review context for the emailed approver.
export interface ApprovalReviewContext {
  contract_title: string;
  requester_name: string;
  status: string;
  can_decide: boolean;
  due_at: ISODateTime | null;
  document_text: string;
  document_truncated: boolean;
}

// A user as surfaced for approver/member dropdowns.
export interface ApproverBrief {
  id: ID;
  full_name: string;
  email: string;
  roles: string[];
}

// A named pool of approvers for a function (Legal Counsel, Finance, …).

// One ordered step of a routing rule's chain.


// ---------------------------------------------------------------------------
// Signatures
// ---------------------------------------------------------------------------

export interface SignatureRequest {
  id: ID;
  org_id: ID;
  contract_id: ID;
  contract_version_id: ID;
  provider: string;
  provider_envelope_id: string | null;
  status: "draft" | "sent" | "delivered" | "completed" | "declined" | "voided";
  sent_by_user_id: ID | null;
  sent_at: ISODateTime | null;
  completed_at: ISODateTime | null;
  signed_contract_version_id: ID | null;
  metadata_json: Record<string, unknown>;
  created_at: ISODateTime;
  updated_at: ISODateTime;
  recipients?: SignatureRecipient[];
}

export interface SignatureRecipient {
  id?: ID;
  name: string;
  email: string;
  role: string | null;
  routing_order?: number;
  status?: string;
}

// ---------------------------------------------------------------------------
// Obligations / renewals
// ---------------------------------------------------------------------------

export type ObligationStatus =
  | "open"
  | "due_soon"
  | "overdue"
  | "completed"
  | "cancelled";

/** dated: has a due date · waiting_event: counts from an event nobody has logged · needs_person: code could not count
 *  a date · no_fixed_date: ongoing or conditional by nature (or a person cleared it) · not_read: extracted before
 *  dates were counted. "Needs a date" = needs_person + not_read. */
export type DateState = "dated" | "waiting_event" | "needs_person" | "no_fixed_date" | "not_read";

/** GET /obligations/summary: the tiles, over exactly the obligations the list shows. `dates` and `needs_date` count
 *  OPEN obligations only. */
export interface ObligationSummary {
  total: number;
  by_status: Record<ObligationStatus, number>;
  dates: Record<DateState, number>;
  needs_date: number;
  line: string;
}

export interface Obligation {
  id: ID;
  org_id: ID;
  contract_id: ID;
  contract_version_id: ID | null;
  contract_title: string | null;
  counterparty_name: string | null;
  owner_user_id: ID | null;
  owner_name: string | null;
  responsible_party: string | null;
  obligation_type: string | null;
  description: string;
  due_date: ISODate | null;
  recurrence: string | null;
  status: ObligationStatus;
  source_citation: Record<string, unknown> | null;
  metadata_json: Record<string, unknown>;
  /** How the date was counted (null for rows extracted before Step 3d). */
  deadline: ObligationDeadline | null;
  /** Worked out by the server on read (backend app/obligations/dates.py): the page never guesses it from text. */
  date_state: DateState;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

/** A contract date (or an event date a person entered) a period counts from.
 *  `conflict` is set when the request form and the contract text disagree and
 *  no person has picked: then `value` is null and nothing is computed. */
export interface DeadlineAnchor {
  name: string;
  value: ISODate | null;
  /** "computed": an expiry code counted from the renewal facts; "change_request": one a
   *  finished renewal/amendment/termination wrote. An "ai" expiry is never an anchor. */
  source: "user" | "form" | "ai" | "computed" | "change_request" | "signature" | null;
  conflict: DateConflict | null;
}

/** Form value vs the contract text's value. `text` may be a phrase
 *  ("continues until terminated") rather than a date. */
export interface DateConflict {
  form: string;
  text: string;
}

/** Mirrors obligations/service._deadline_view. Code computes every date from
 *  the clause's wording; `formula` shows the sum, `reason` why there is none. */
export interface ObligationDeadline {
  formula: string | null;
  reason: string | null;
  /** End of an ongoing duty — never a due date, so it can't go overdue. */
  ends_on: ISODate | null;
  anchor: DeadlineAnchor | null;
  /** The day the triggering event happened, as a person entered it. */
  anchor_date: ISODate | null;
  set_by_person: boolean;
  confirmed: boolean;
  confirmed_by: ID | null;
  confirmed_at: ISODateTime | null;
  needs_reconfirm: boolean;
  /** The re-count after an anchor moved, shown beside the confirmed date. */
  recomputed: {
    due: ISODate | null;
    ends_on: ISODate | null;
    formula: string | null;
    reason: string | null;
    anchor: DeadlineAnchor | null;
  } | null;
}

export type RenewalDatesStatus = "confirmed" | "needs_reconfirm" | "needs_person" | "calculated";

export interface RenewalFormulas {
  expiration_date?: string;
  notice_date?: string;
  window_opens?: string;
  next_expiration_date?: string;
}

export interface RenewalEvent {
  id: ID;
  org_id: ID;
  contract_id: ID;
  contract_title?: string | null;
  contract_version_id: ID | null;
  expiration_date: ISODate | null;
  notice_date: ISODate | null;
  renewal_window_starts_at: ISODate | null;
  owner_user_id: ID | null;
  decision: "undecided" | "renew" | "terminate" | "renegotiate";
  decision_note: string | null;
  /** The next term's end if it renews — shown only, never applied. */
  next_expiration_date: ISODate | null;
  formulas: RenewalFormulas;
  date_reason: string | null;
  date_conflict: DateConflict | null;
  /** null for an event extracted before Step 3d (no formulas). */
  dates_status: RenewalDatesStatus | null;
  metadata_json: Record<string, unknown>;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface RenewalRecommendation {
  decision: "renew" | "terminate" | "renegotiate";
  rationale: string;
  confidence: "low" | "medium" | "high";
  generated: boolean;
}

// ---------------------------------------------------------------------------
// Contract Brain
// ---------------------------------------------------------------------------

export type BrainScope = "contract" | "portfolio";

export interface BrainSearchSemanticHit {
  contract_id: ID;
  contract_title: string;
  text: string;
  score: number;
  cited?: boolean;
}

export interface BrainSearchClauseHit {
  clause_id: ID;
  contract_id: ID;
  contract_title: string;
  clause_type: string;
  heading: string | null;
  excerpt: string;
}

export interface BrainSearchTextHit {
  contract_id: ID;
  contract_title: string;
  matches: { start_char: number; end_char: number; excerpt: string }[];
}

export interface BrainSearchResponse {
  query: string;
  semantic: BrainSearchSemanticHit[];
  clauses: BrainSearchClauseHit[];
  text: BrainSearchTextHit[];
}

// A "which / how many contracts" answer (answer_mode "database_filter"): code
// ran the question over every accessible contract. Mirrors the backend RESULT.
export interface PortfolioMatch {
  contract_id: ID;
  title: string;
  counterparty_name: string | null;
  why: string[];
}

export interface PortfolioUnknown {
  contract_id: ID;
  title: string;
  reason: string;
}

// The AI's reading of contract wording, run as a tabular review.
export interface PortfolioReading {
  tabular_review_id: ID | null;
  contracts: number;
  done: number;
  failed: number;
  estimate_usd: number;
  started: boolean;
}

export interface BrainQuery {
  id: ID;
  org_id: ID;
  query_scope: BrainScope;
  question: string;
  contract_id: ID | null;
  answer: string;
  citations: Citation[];
  retrieval_metadata: {
    scope: string;
    source_count: number;
    graph_facts: number;
    vector_chunks: number;
    fulltext_clauses: number;
    contract_ids: string[];
    confidence: "high" | "medium" | "low";
    citation_review: string;
    limitations: string | null;
    sources?: BrainSearchResponse;
    grounding?: number;
    verified_citations?: number;
    total_citations?: number;
    model_confidence?: "high" | "medium" | "low";
    answer_mode?: string;
    withheld_for_viewer?: boolean;
    // answer_mode "database_filter" only:
    filter?: Record<string, unknown>;
    conditions?: string[];
    total?: number;
    checked?: number;
    matched?: number;
    matches?: PortfolioMatch[];
    unknown?: PortfolioUnknown[];
    unknown_reasons?: Record<string, number>;
    not_checked?: string[];
    reading?: PortfolioReading | null;
    complete?: boolean;
    count_only?: boolean;
  };
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

// ---------------------------------------------------------------------------
// Tabular review
// ---------------------------------------------------------------------------

export interface TabularReview {
  id: ID;
  org_id: ID;
  name: string;
  source_contract_ids: ID[];
  status: "draft" | "running" | "complete";
  metadata_json: Record<string, unknown>;
  created_by_user_id: ID;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface TabularReviewColumn {
  id: ID;
  tabular_review_id: ID;
  name: string;
  prompt: string;
  position: number;
  metadata_json: Record<string, unknown>;
}

export type TabularCellStatus =
  | "pending"
  | "running"
  | "complete"
  | "failed"
  | "needs_review";

export interface TabularReviewCell {
  id: ID;
  tabular_review_id: ID;
  column_id: ID;
  contract_id: ID;
  status: TabularCellStatus;
  answer: string | null;
  reasoning: string | null;
  citations: Citation[] | null;
  confidence: "high" | "medium" | "low" | null;
  error_message: string | null;
}

export interface TabularReviewDetail {
  review: TabularReview;
  columns: TabularReviewColumn[];
  cells: TabularReviewCell[];
}

export interface TabularReviewChat {
  id: ID;
  tabular_review_id: ID;
  role: "user" | "assistant";
  content: string;
  citations: Citation[] | null;
  created_at: ISODateTime;
}

// ---------------------------------------------------------------------------
// Notifications / jobs / admin / debug / search
// ---------------------------------------------------------------------------

export interface Notification {
  id: ID;
  user_id: ID;
  org_id: ID;
  channel: string;
  event_type: string;
  subject: string | null;
  body: string | null;
  status: string;
  provider_message_id: string | null;
  sent_at: ISODateTime | null;
  read_at: ISODateTime | null;
  error_message: string | null;
  metadata_json: Record<string, unknown>;
  created_at: ISODateTime;
}

export type JobStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled";

/** How many jobs are in each state across ALL jobs, not just the page on screen. */
export type JobCounts = Record<JobStatus, number> & { total: number };

export interface JobRun {
  id: ID;
  org_id: ID;
  job_type: string;
  resource_type: string;
  resource_id: ID;
  idempotency_key: string | null;
  status: JobStatus;
  /** Whole percent, 0 to 100 (the worker writes 5, then 100 when done). */
  progress: number;
  started_at: ISODateTime | null;
  finished_at: ISODateTime | null;
  error_message: string | null;
  error_stack: string | null;
  attempt_count: number;
  celery_task_id: string | null;
  metadata_json: Record<string, unknown>;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface AdminSetting {
  id: ID;
  org_id: ID;
  key: string;
  value: unknown;
  is_secret: boolean;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface ConfigStatus {
  claude: { configured: boolean; mock: boolean };
  reducto: { configured: boolean; mock: boolean };
  resend: { configured: boolean; mock: boolean };
  docusign: { configured: boolean; mock: boolean };
  storage_root: string;
  debug: boolean;
}

export interface ContractTextSearchResult {
  contract_id: ID;
  contract_title: string;
  text_snapshot_id: ID;
  contract_version_id: ID;
  matches: { start_char: number; end_char: number; excerpt: string }[];
}

export interface ClauseSearchResult {
  clause_id: ID;
  contract_id: ID;
  contract_title: string;
  contract_version_id: ID;
  text_snapshot_id: ID;
  clause_type: string;
  heading: string;
  /** Stated by the server as a word, or null when it did not say. Not a number. */
  confidence: "high" | "medium" | "low" | null;
  excerpt: string;
}

export interface ApiError {
  status: number;
  message: string;
  detail?: unknown;
}

export interface IntakeDocument {
  id: string; filename: string; mime_type: string; size_bytes: number;
  extracted_chars: number; extracted_text?: string | null;
  extraction_quality: number | null; created_at: string | null;
}

// ---------------------------------------------------------------------------
// Trademarks
// ---------------------------------------------------------------------------

export type TrademarkStatus =
  | "draft"
  | "filed"
  | "prosecuting"
  | "registered"
  | "opposed"
  | "renewal_pending"
  | "abandoned"
  | "lapsed"
  | "renewed"
  // After filing: where the application stands with the office.
  | "examination"
  | "published"
  | "opposition_period"
  | "refused"
  | "withdrawn";
export type TrademarkType = "word_mark" | "device_mark" | "combination" | "sound" | "collective";
export type TrademarkWorkflowState = "intake" | "review" | "active";
export type TrademarkSource = "intake";

export type TrademarkDecision = "proceed" | "conditional" | "reject";
export type TrademarkSearchPurpose = "preliminary" | "detailed";

/** Where a trademark's clearance case stands, from its Legal Intake request and workflow run. */
export interface TrademarkCase {
  request_id: ID;
  request_ref: string | null;
  request_status: string;
  /** The request's subject, e.g. "Examination report response: ZQ"; tells a response from the clearance. */
  title: string | null;
  flow_name: string | null;
  run_status: string | null;
  step_index: number | null;
  step_total: number | null;
  step_name: string | null;
  step_status: string | null;
  assignee_user_id: ID | null;
  assignee_name: string | null;
}

export interface Trademark {
  id: ID;
  org_id: ID;
  name: string;
  description: string | null;
  status: TrademarkStatus;
  trademark_type: TrademarkType;
  jurisdiction: string;
  jurisdictions: string[] | null;
  nice_class: string | null;
  goods_services: string | null;
  filing_context: Record<string, unknown> | null;
  filed_on: ISODateTime | null;
  renewal_due_on: ISODateTime | null;
  workflow_state: TrademarkWorkflowState;
  source: TrademarkSource;
  source_intake_request_id: ID | null;
  decision: TrademarkDecision | null;
  decision_conditions: string | null;
  decided_by_user_id: ID | null;
  decided_at: ISODateTime | null;
  application_number: string | null;
  filing_form: string | null;
  portal_reference: string | null;
  docket_number: string | null;
  /** The next date something is due with the office, and what it is. */
  next_action_on: ISODateTime | null;
  next_action_note: string | null;
  case: TrademarkCase | null;
  /** Examination / opposition responses opened on this mark; each is its own workflow run. */
  responses: TrademarkCase[];
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface TrademarkCreatePayload {
  name: string;
  description?: string | null;
  trademark_type?: TrademarkType;
  jurisdiction: string;
  jurisdictions?: string[];
  nice_class?: string | null;
  goods_services?: string | null;
  filing_context?: Record<string, unknown> | null;
  filed_on?: ISODateTime | null;
  renewal_due_on?: ISODateTime | null;
}

export interface TrademarkUpdatePayload {
  name?: string;
  description?: string | null;
  status?: TrademarkStatus;
  trademark_type?: TrademarkType;
  jurisdiction?: string;
  jurisdictions?: string[];
  nice_class?: string | null;
  goods_services?: string | null;
  filing_context?: Record<string, unknown> | null;
  filed_on?: ISODateTime | null;
  renewal_due_on?: ISODateTime | null;
}

export interface IntakeSubmitPayload {
  name: string;
  description?: string | null;
  trademark_type?: TrademarkType;
  nice_class?: string | null;
  goods_services?: string | null;
  jurisdictions?: string[];
  filing_context?: Record<string, unknown> | null;
  renewal_due_on?: ISODateTime | null;
  search_query_id?: string | null;
  business_unit?: string | null;
  business_unit_spoc?: string | null;
}

export interface TrademarkComment {
  id: ID;
  trademark_id: ID;
  parent_comment_id: ID | null;
  author_user_id: ID | null;
  author_name: string;
  body: string;
  created_at: ISODateTime;
}

export interface TrademarkCommentCreate {
  body: string;
  parent_comment_id?: string | null;
}

export interface TrademarkAwaitingAction {
  trademark_id: ID;
  name: string;
  step_name: string | null;
  request_id: ID;
}

export interface TrademarkDashboardMetrics {
  total_trademarks: number;
  active_prosecutions: number;
  upcoming_renewals: number;
  by_status: Record<string, number>;
  cases_by_step: Record<string, number>;
  awaiting_my_action: TrademarkAwaitingAction[];
}

export interface RenewalCalendarEntry {
  id: ID;
  name: string;
  status: TrademarkStatus;
  jurisdiction: string;
  nice_class?: string | null;
  filed_on?: ISODateTime | null;
  description?: string | null;
  source: TrademarkSource;
  renewal_due_on: ISODateTime;
  overdue: boolean;
}

export interface PortfolioRenewalsResponse {
  records: RenewalCalendarEntry[];
  total_with_dates: number;
  skipped_unparseable: number;
  overdue_count: number;
  due_next_90d: number;
}

export interface TrademarkSummary {
  id: ID;
  name: string;
  status: TrademarkStatus;
  jurisdiction: string;
}

// -- Search-similar --

export type TrademarkRiskLevel = "high" | "medium" | "low" | "context_only";
export type SourceStatus = "complete" | "error" | "timeout" | "not_configured";

export interface SearchSimilarRequest {
  trademark_name: string;
  description?: string;
  trademark_type?: TrademarkType;
  jurisdictions?: string[];
  nice_class_hint?: string[];
  min_match_score?: number;
  trademark_id?: ID | null;
  purpose?: TrademarkSearchPurpose | null;
}

export interface InternalPortfolioResult {
  trademark_id: ID;
  name: string;
  similarity_score: number;
  status: string;
  jurisdiction: string;
  nice_class?: string | null;
  filed_on?: ISODateTime | null;
  risk_level: TrademarkRiskLevel;
}

export interface DocumentExtractResult {
  extract_id: ID;
  name?: string | null;
  similarity_score: number;
  jurisdiction?: string | null;
  tm_number?: string | null;
  filed_on?: string | null;
  goods_services?: string | null;
  source_filename: string;
  page_start: number;
  page_end: number;
  risk_level: TrademarkRiskLevel;
}

export interface WebSearchResult {
  title: string;
  url: string;
  snippet: string;
  relevance: TrademarkRiskLevel;
}

export interface SignaResult {
  signa_id: string;
  mark_text: string;
  similarity_score: number;
  status_primary?: string | null;
  office_code?: string | null;
  filing_date?: ISODateTime | null;
  owner_name?: string | null;
  nice_classes: number[];
  risk_level: TrademarkRiskLevel;
}

export interface TmSearchResult {
  tmsearch_id: string;
  mark_text: string;
  similarity_score: number;
  status?: string | null;
  office_code?: string | null;
  application_number?: string | null;
  registration_number?: string | null;
  filed_date?: ISODateTime | null;
  protection_countries: string[];
  image_url?: string | null;
  risk_level: TrademarkRiskLevel;
}

export interface SourceResult {
  status: SourceStatus;
  provider?: string | null;
  results: Record<string, unknown>[];
  error_message?: string | null;
  hidden_count?: number;
  screening_failed?: boolean;
}

export interface HiddenWebResult {
  hidden: true;
  index: number;
  reason: "offensive_language";
}

export interface RevealedWebResult {
  index: number;
  title: string;
  url: string;
  snippet: string;
}

export interface RevealWebResultsResponse {
  query_id: string;
  results: RevealedWebResult[];
}

export interface SearchSummary {
  high_risk_count: number;
  medium_risk_count: number;
  low_risk_count: number;
  recommendation: "proceed_with_caution" | "review_recommended" | "clear_to_proceed";
}

export interface SearchSimilarResponse {
  query_id: string;
  sources: Record<string, SourceResult>;
  summary: SearchSummary;
}

// -- Document extraction --

export type FieldDataType = "string" | "number" | "date" | "boolean";
export type DocumentExtractTemplate = "generic" | "ip_india_journal";

export interface FieldDefinition {
  name: string;
  data_type: FieldDataType;
  order: number;
  anchor: string;
  regex_override?: string | null;
}

export interface UploadDocumentResponse {
  doc_id: string;
  filename: string;
  total_pages: number;
}

export interface ExtractRequest {
  doc_id: string;
  page_start: number;
  page_end: number;
  template: DocumentExtractTemplate;
  field_schema: FieldDefinition[];
}

export interface ExtractedRecord {
  page_number: number;
  entry_index: number;
  fields: Record<string, unknown>;
  used_ocr: boolean;
  warnings: string[];
}

export interface ExtractResponse {
  doc_id: string;
  records: ExtractedRecord[];
  warnings: string[];
}

export interface IngestRequest {
  doc_id: string;
  source_filename: string;
  page_start: number;
  page_end: number;
  template: DocumentExtractTemplate;
  field_schema: FieldDefinition[];
  records: ExtractedRecord[];
}

export interface IngestResponse {
  ingested_count: number;
  record_ids: string[];
}

// -- Integrations --

export interface IntegrationStatusEntry {
  configured: boolean;
  status: string;
  detail?: string | null;
}

export interface IntegrationStatusResponse {
  signa: IntegrationStatusEntry;
  serper: IntegrationStatusEntry;
  postgres: IntegrationStatusEntry;
}

// -- NICE-class suggestion, conflict explanation, portfolio digest/stats --

export interface ClassSuggestionRequest {
  name: string;
  description?: string;
}

export interface ClassSuggestionResponse {
  nice_class: string;
  heading: string;
  reasoning: string;
  cached: boolean;
}

export interface ExplainConflictRequest {
  trademark_name: string;
  description?: string | null;
  source: string;
  conflict_name: string;
  jurisdiction?: string | null;
  status?: string | null;
  match_score?: number | null;
  risk_level?: TrademarkRiskLevel | null;
}

export interface ExplainConflictResponse {
  explanation: string;
  cached: boolean;
}

export interface PortfolioDigestResponse {
  digest_date: string;
  summary: string;
  stats: Record<string, unknown>;
  generated: boolean;
}

export interface PortfolioStatsResponse {
  total: number;
  by_status: Record<string, number>;
  by_jurisdiction: Record<string, number>;
  by_nice_class: Record<string, number>;
  filed_last_30d: number;
  filed_last_90d: number;
  upcoming_renewals_90d: number;
  renewal_pending: number;
  lapsed: number;
  by_step: Record<string, number>;
  by_decision: Record<string, number>;
}

export interface TrademarkSearchRun {
  id: ID;
  query_id: string;
  trademark_id: ID | null;
  purpose: TrademarkSearchPurpose | null;
  risk_level: TrademarkRiskLevel | null;
  notes: string | null;
  query: Record<string, unknown>;
  summary: SearchSummary;
  created_by_user_id: ID | null;
  created_at: ISODateTime;
}

export interface TrademarkSearchRunDetail extends TrademarkSearchRun {
  sources: Record<string, SourceResult>;
}

export interface SearchRunUpdatePayload {
  risk_level?: TrademarkRiskLevel | null;
  notes?: string | null;
}

export interface TrademarkDecisionPayload {
  decision: TrademarkDecision;
  conditions?: string | null;
  escalate?: boolean;
}

export interface TrademarkFilingPayload {
  application_number?: string | null;
  filing_form?: string | null;
  portal_reference?: string | null;
  docket_number?: string | null;
  filed_on?: ISODateTime | null;
}

/** An LTE's update on a filed mark. A date given as null clears the next date. */
export interface TrademarkPostFilingPayload {
  note: string;
  stage?: TrademarkStatus | null;
  next_action_on?: ISODateTime | null;
  next_action_note?: string | null;
}

/** An examination report or opposition that needs a response. */
export interface TrademarkResponsePayload {
  kind: "examination" | "opposition";
  summary: string;
  reference?: string | null;
  due_on?: ISODateTime | null;
}

/** The trademark a Legal Intake request carries. */
export interface TrademarkByRequest {
  trademark_id: string;
}

export interface TrademarkActivityEntry {
  id: ID;
  event_type: string;
  title: string;
  actor_user_id: ID | null;
  actor_name: string | null;
  created_at: ISODateTime;
  source: "trademark" | "request";
}

export interface TrademarkFromIntakeRequest {
  trademark_type?: TrademarkType;
  nice_class?: string | null;
  goods_services?: string | null;
  jurisdictions?: string[];
  filing_context?: Record<string, unknown> | null;
  renewal_due_on?: ISODateTime | null;
}

export interface IntegrationTestResponse {
  status: string;
  detail?: string | null;
  latency_ms?: number | null;
}

export interface IntakeParty { name: string; role: string; is_person?: boolean; }

// ---- Legal notices + court sync (spec 018) ------------------------------
export type NoticeDirection = "received" | "sent";
export type NoticeStatus = "draft" | "open" | "acknowledged" | "responded" | "escalated" | "closed";
export type NoticeClosureReason = "closed" | "not_ours" | "moved_to_intake" | "decided";
export type NoticeSource = "upload" | "email" | "discovery" | "outgoing";
export type NoticeReceivedVia = "courier" | "process_server" | "post" | "email" | "hand" | "other";
export type NoticePriority = "Critical" | "High" | "Medium" | "Low";
export type NoticeReviewState = "reading" | "matching" | "needs_review" | "passed" | "reviewed" | "not_applicable";
export type NoticeCheckKey = "reading" | "entity" | "category" | "deadline" | "court_case";
export type NoticeTab = "open" | "needs_review" | "confirm_match" | "closed" | "all" | "mine" | "to_check";
export type NoticeRaisedBy = "us" | "them";
export type NoticeRaisedBySource = "auto" | "person";
export type NoticeSort = "newest" | "deadline" | "priority";
export type NoticeStepKey =
  | "received" | "ai_read" | "check_details" | "assign" | "acknowledge" | "paper_notice"
  | "notice_sent" | "response_recorded" | "hearings" | "close";
export type NoticeStepState = "done" | "now" | "next" | "skipped";
export type NoticeNowAction =
  | "review" | "reassign" | "acknowledge" | "complete_step" | "approve_step"
  | "mark_sent" | "record_response" | "open_court" | "close";
export type LegalNeed = "advice" | "draft_reply" | "represent" | "other";
export type CourtLevel = "SC" | "HC" | "DC" | "TRIBUNAL";
export type CourtMatchState =
  | "none" | "queued" | "waiting_refresh" | "linked" | "needs_confirmation" | "left_unlinked" | "unavailable";
export type CourtMatchMethod = "cnr_verified" | "case_number_match" | "single_name_match" | "confirmed_by_person" | "auto_identified";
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
  | "enter_court_facts" | "legal_hold" | "delete" | "review_updates" | "record_outcome" | "add_hearing" | "record_settlement_offer";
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
  court_name: string | null; case_number: string | null; case_type: string | null;
}
export interface NoticeRow {
  id: ID; ref: string; direction: NoticeDirection; status: NoticeStatus;
  closure_reason: NoticeClosureReason | null; subject: string | null;
  legal_entity: NamedRef | null; category: NoticeCategoryRef | null;
  owner: NamedRef | null; team: NamedRef | null; priority: NoticePriority | null;
  counterparty_name: string | null;
  received_on: ISODate | null; created_at: ISODateTime;
  next_deadline: NoticeDeadlineSummary | null;
  court: NoticeCourtSummary | null; court_match_state: CourtMatchState;
  acknowledged: boolean; acknowledged_at: ISODateTime | null;
  /** Minutes since assignment while unacknowledged (open, not responded/closed); else null. */
  waiting_minutes: number | null /* int */;
  review_state: NoticeReviewState; failed_checks: NoticeCheckKey[];
  possible_duplicate_of: NoticeRefLink | null;
  raised_by: NoticeRaisedBy; raised_by_source: NoticeRaisedBySource; raised_by_reason: string | null;
}
export interface RaisedCounts { us: number; them: number }
export interface NoticeListResponse { items: NoticeRow[]; total: number; page: number; page_size: number }
export interface NoticeListParams {
  tab?: NoticeTab; raised_by?: NoticeRaisedBy; sort?: NoticeSort; q?: string; legal_entity_id?: ID; category_id?: ID; team_id?: ID; owner_user_id?: ID;
  status?: NoticeStatus; priority?: NoticePriority; direction?: NoticeDirection; court_level?: CourtLevel;
  court?: string; case_number?: string; received_from?: ISODate; received_to?: ISODate;
  deadline_from?: ISODate; deadline_to?: ISODate; unacknowledged?: boolean; unassigned?: boolean; court_stale?: boolean; page?: number; page_size?: number;
}
export interface NoticeViewer { can_see_all: boolean; can_create: boolean; can_update: boolean; is_admin: boolean }
export interface NoticeSummary {
  viewer: NoticeViewer;
  /** Queue counts are null when the viewer lacks notice:read. */
  tabs: { open: number; needs_review: number | null; confirm_match: number | null;
          possible_cases: number | null; closed: number; mine: number; to_check: number | null;
          review: number | null };
  open_raised: RaisedCounts; hearings_this_month: number; next_hearing: NoticeNextHearing | null;
  overdue: number; due_this_week: number; unacknowledged: number; unassigned: number; unconfirmed_deadlines: number;
  /** Distinct linked court cases behind the viewer's open notices whose court data is stale, failing or not verified. */
  court_stale: number;
}

export interface NoticeNextHearing { hearing_on: ISODate; notice_id: ID; ref: string; court_name: string | null }
export interface AiSuggestion<T> { value: T | null; confidence: AiConfidence; page: number | null }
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
  deadline: { facts: NoticeDeadlineFacts | null; confidence: AiConfidence; page: number | null };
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
  document_date: ISODate | null; document_date_source: "reading" | "person" | null;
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
  workflow: NoticeWorkflowView; legal_requests: number;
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
  identification: CaseIdentification | null; key_dates: KeyDate[];
  court_status: CourtStatus; court_data_stale: boolean; department: string | null;
  department_source: "ai" | "user" | null; risk: NoticeRisk | null; our_counsel: string | null;
  counsel_suggestions: string[]; business_contact: NamedRef | null; next_hearing: Hearing | null;
  outcomes_due: number /* int */; court_updates: CourtUpdate[]; to_review: number /* int */;
  /** Server-computed: actions valid for this state AND this viewer (FR-099). */
  allowed_actions: NoticeAction[];
  /** Open runs first, then the last 20 done / cancelled (A5.15). */
  runs: NoticeRun[];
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
  has_file: boolean; retrieved_at: ISODateTime | null;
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
  status: "pending" | "linked" | "confirmed" | "rejected" | "superseded";
  decided_by: NamedRef | null; decided_at: ISODateTime | null; created_notice_id: ID | null;
  created_at: ISODateTime;
}
export interface CourtGate { enabled: boolean; mode: "live" | "mock" | "off" }
export interface CourtPanel {
  our_party: string | null;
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
  health: {
    ok: number; stale: number; not_verified: number; failing: number; stopped: number; total: number;
    /** Stale / failing / not-verified cases with an open notice and no check running, and what refreshing them costs. */
    refreshable: number; refresh_estimate_inr: number;
  };
  aliases: { legal_entity_id: ID; name: string; aliases: string[]; active: boolean }[];
  settings: {
    monthly_budget_inr: number | null; alert_thresholds_pct: number[];
    /** The check schedule: automatic checks on/off, days between checks of a quiet case, days ahead that make a case daily. */
    auto_checks: boolean; check_every_days: number; daily_window_days: number;
  };
  schedule: {
    sync_time_ist: string; discovery_time_ist: string; poll_every_minutes: number;
    daily_when: string[]; weekly_when: string; final_checks_days: number[];
    stale_days: { daily: number; weekly: number }; failures_before_not_verified: number;
    refresh_wait_minutes: number;
  };
}

// ---- request payloads (mirror the Pydantic request models) ---------------
export interface NoticeDeadlineEntry { due_date: ISODate; title: string }
export interface NoticeOutgoingCreate {
  subject: string; counterparty_name: string; legal_entity_id: ID; category_id: ID;
  notice_date?: ISODate | null; summary?: string | null; priority?: NoticePriority | null;
  reply_deadline?: NoticeDeadlineEntry | null;
}
export interface DeadlinePreviewRequest {
  deadline_facts: NoticeDeadlineFacts;
  notice_date?: ISODate | null; received_on?: ISODate | null; served_on?: ISODate | null;
}
export interface NoticePatch {
  subject?: string | null; summary?: string | null; counterparty_name?: string | null;
  notice_date?: ISODate | null; received_on?: ISODate | null; served_on?: ISODate | null;
  received_via?: NoticeReceivedVia | null; priority?: NoticePriority | null; draft_reply?: string | null;
  raised_by?: NoticeRaisedBy | null;
  department?: string | null; risk?: NoticeRisk | null; our_counsel?: string | null; business_contact_user_id?: ID | null;
}
export interface NoticeReviewSubmit {
  category_id?: ID | null; legal_entity_id?: ID | null; subject?: string | null; summary?: string | null;
  counterparty_name?: string | null; notice_date?: ISODate | null; received_on?: ISODate | null;
  served_on?: ISODate | null; court_name?: string | null; court_level?: CourtLevel | null;
  case_number?: string | null; case_type?: string | null; case_year?: number | null;
  printed_cnr?: string | null; parties?: CourtParty[] | null; deadline_facts?: NoticeDeadlineFacts | null;
  priority?: NoticePriority | null; confirm?: boolean;
  raised_by?: NoticeRaisedBy | null;
}
export interface ReassignRequest { owner_user_id: ID; team_id?: ID | null; reason?: string | null }
export interface ResponseRecord { summary: string; responded_on: ISODate }
export interface NoticeCategoryCreate { key: string; name: string; description?: string | null }
export interface NoticeCategoryPatch { name?: string | null; description?: string | null; active?: boolean | null }
export interface NoticeRoutingRuleCreate {
  name: string; category_id?: ID | null; legal_entity_id?: ID | null; court_level?: CourtLevel | null;
  match_priority?: NoticePriority | null; team_id: ID; ack_limit_minutes: number; priority: NoticePriority;
  active?: boolean;
}
export interface NoticeRoutingRulePatch {
  name?: string | null; category_id?: ID | null; legal_entity_id?: ID | null; court_level?: CourtLevel | null;
  match_priority?: NoticePriority | null; team_id?: ID | null; ack_limit_minutes?: number | null;
  priority?: NoticePriority | null; active?: boolean | null;
}
export interface CourtSearchRequest {
  cnr?: string | null; case_number?: string | null; court_level?: CourtLevel | null;
  filing_year?: number | null; party_name?: string | null;
}
export interface CourtFactsRequest {
  next_hearing_date?: ISODate | null; status?: string | null; stage?: string | null;
  order?: { order_date: ISODate; description: string } | null;
}
export interface CourtSettingsPatch {
  monthly_budget_inr?: number | null; alert_thresholds_pct?: number[] | null;
  auto_checks?: boolean; check_every_days?: number; daily_window_days?: number;
}
export interface CourtRefreshStaleResult { queued: number; already_running: number }

// ---------------------------------------------------------------------------
// AI usage & cost analytics (/analytics/ai-usage)
// ---------------------------------------------------------------------------

export interface AiUsageOperation {
  prompt_key: string;
  label: string;
  category: string;
  model: string;
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  avg_prompt_tokens: number;
  avg_completion_tokens: number;
  avg_latency_ms: number | null;
  cost: number;
  cost_per_call: number;
}

// Exam traffic split (specs/005-ai-eval-baseline/plan.md): "real" excludes calls the AI exam made.
export type AiUsageTraffic = "real" | "exam";

export interface AiUsageSummary {
  currency: string;
  window_days: number;
  traffic: AiUsageTraffic; // echoes the filter the figures were computed with
  totals: {
    calls: number;
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
    cost: number;
    cost_per_call: number;
  };
  by_operation: AiUsageOperation[];
  by_category: { category: string; calls: number; cost: number }[];
  daily: { date: ISODate; calls: number; cost: number }[];
  rates: { model_family: string; input_per_m: number; output_per_m: number }[];
}

// ---------------------------------------------------------------------------
// Org-unit hierarchy + scoped, hierarchical RBAC (org-units, role-grants,
// delegations) — mirrors the API contract exactly, copied verbatim from
// specs/002-org-hierarchy-rbac/plan.md.
// ---------------------------------------------------------------------------

export interface OrgUnitResponse {
  id: ID;
  org_id: ID;
  name: string;
  parent_id: ID | null;
  is_root: boolean;
  depth: number;
  path_names: string[];
  child_count: number;
  active_grant_count: number;
  deleted_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface OrgUnitReparentEntry {
  org_unit_id: ID;
  name: string;
  from_parent_id: ID | null;
  to_parent_id: ID | null;
}

export interface OrgUnitDeleteResponse {
  deleted_org_unit_id: ID;
  reparented: OrgUnitReparentEntry[];
}

export interface RoleGrantResponse {
  id: ID;
  org_id: ID;
  user_id: ID;
  user_label: string;
  role_id: ID;
  role_name: string;
  allows_hierarchy_rollup: boolean;
  org_unit_id: ID;
  org_unit_name: string;
  valid_from: string | null;
  valid_to: string | null;
  is_active: boolean;
  revoked_at: string | null;
  revoked_by_user_id: ID | null;
  created_at: string;
  created_by_user_id: ID | null;
}

export type DelegationStatus = "active" | "revoked";

export interface DelegationResponse {
  id: ID;
  org_id: ID;
  delegator_user_id: ID;
  delegator_label: string;
  delegate_user_id: ID;
  delegate_label: string;
  role_id: ID | null;
  role_name: string | null;
  org_unit_id: ID | null;
  org_unit_name: string | null;
  start_date: string;
  end_date: string;
  status: DelegationStatus;
  is_active: boolean;
  can_revoke: boolean;
  revoked_at: string | null;
  revoked_by_user_id: ID | null;
  created_at: string;
  created_by_user_id: ID | null;
}

export interface DelegationEligibilityEntry {
  role_id: ID;
  role_name: string;
  allows_hierarchy_rollup: boolean;
  org_unit_id: ID;
  org_unit_name: string;
  valid_to: string | null;
}

// ---------------------------------------------------------------------------
// Menu / screen-level security (VIEW/ADD/EDIT/DELETE) — mirrors the API
// contract exactly, copied verbatim from
// specs/003-menu-screen-security/plan.md.
// ---------------------------------------------------------------------------

export type ActionLevelCode = "VIEW" | "ADD" | "EDIT" | "DELETE";
export type MenuNodeType = "group" | "screen_link";

export interface ActionLevelResponse {
  id: ID;
  code: ActionLevelCode;
  rank: number;
}

export interface MenuNode {
  id: ID;
  parent_id: ID | null;
  label: string;
  icon: string | null;
  menu_type: MenuNodeType;
  sequence_order: number;
  screen_id: ID | null;
  screen_code: string | null;
  route_path: string | null;
  action_level: ActionLevelCode | null;
  children: MenuNode[];
}

export interface MenuTreeResponse {
  org_unit_id: ID | null;
  nodes: MenuNode[];
}

export interface ScreenAccessEntry {
  screen_id: ID;
  screen_code: string;
  route_path: string;
  action_level: ActionLevelCode;
  rank: number;
}

export interface MyScreenAccessResponse {
  org_unit_id: ID | null;
  screens: ScreenAccessEntry[];
}

export interface ScreenResponse {
  id: ID;
  code: string;
  name: string;
  module: string;
  route_path: string;
  is_enforced: boolean;
}

export interface ScreenGrantResponse {
  id: ID;
  org_id: ID;
  role_id: ID;
  role_name: string;
  role_is_builtin_admin: boolean;
  allows_hierarchy_rollup: boolean;
  screen_id: ID;
  screen_code: string;
  screen_name: string;
  org_unit_id: ID | null;
  org_unit_name: string | null;
  max_action_level_id: ID;
  max_action_level: ActionLevelCode;
  max_action_rank: number;
  is_locked: boolean;
  is_active: boolean;
  revoked_at: string | null;
  revoked_by_user_id: ID | null;
  created_at: string;
  created_by_user_id: ID | null;
  updated_at: string;
  updated_by_user_id: ID | null;
}

export interface ScreenGrantCreate {
  role_id: ID;
  screen_id: ID;
  org_unit_id?: ID | null;
  action_level: ActionLevelCode;
}

export interface ScreenGrantUpdate {
  action_level: ActionLevelCode;
}

// ---------------------------------------------------------------------------
// Approval chains (feature 004 — condition-driven, materialized approval
// chains). Mirrors the API contract exactly — copy verbatim, do not "improve".
// ---------------------------------------------------------------------------

export type ConditionOperator = "gt" | "lt" | "eq" | "in" | "contains";
export type ChainSubjectType = "contract" | "intake_request";
export type ChainInstanceStatus = "pending" | "approved" | "rejected" | "cancelled";
export type ChainRequirementStatus = "pending" | "approved" | "rejected" | "cancelled";
export type ChainApprovalMode = "sequential" | "parallel";
export type ChainStepType = "action" | "approval";
export type ChainHistoryAction =
  | "instance_created"
  | "materialized"
  | "approved"
  | "rejected"
  | "recalculated"
  | "blocked_no_eligible_approver"
  | "instance_completed"
  | "instance_rejected";

export interface ConditionExpression {
  field: string;
  operator: ConditionOperator;
  value: string | number | boolean | Array<string | number | boolean> | null;
}

export interface ConditionFieldDescriptor {
  name: string;
  type: "number" | "string" | "boolean";
  label: string;
}

export interface ConditionFieldCatalogResponse {
  module: ChainSubjectType;
  operators: ConditionOperator[];
  fields: ConditionFieldDescriptor[];
}

export interface ChainStepRuleResponse {
  id: ID;
  org_id: ID;
  step_id: ID;
  is_base_requirement: boolean;
  condition_expression: ConditionExpression | null;
  condition_text: string | null;
  required_role_id: ID;
  required_role_name: string;
  sequence_order: number;
  description: string | null;
  is_active: boolean;
  created_at: string;
  created_by_user_id: ID | null;
  updated_at: string;
  updated_by_user_id: ID | null;
}

export interface ChainStepResponse {
  id: ID;
  org_id: ID;
  definition_id: ID;
  step_key: string;
  name: string;
  sequence_order: number;
  step_type: ChainStepType;
  approval_mode: ChainApprovalMode;
  rules: ChainStepRuleResponse[];
  created_at: string;
  created_by_user_id: ID | null;
  updated_at: string;
  updated_by_user_id: ID | null;
}

export interface ChainDefinitionResponse {
  id: ID;
  org_id: ID;
  name: string;
  module: ChainSubjectType;
  version: number;
  is_active: boolean;
  is_default_seeded: boolean;
  steps: ChainStepResponse[];
  created_at: string;
  created_by_user_id: ID | null;
  updated_at: string;
  updated_by_user_id: ID | null;
}

export interface ChainInstanceSummary {
  id: ID;
  org_id: ID;
  definition_id: ID;
  definition_name: string;
  module: ChainSubjectType;
  module_record_id: ID;
  module_record_label: string;
  org_unit_id: ID;
  org_unit_name: string;
  current_step_id: ID | null;
  current_step_key: string | null;
  status: ChainInstanceStatus;
  is_blocked: boolean;
  pending_requirement_count: number;
  started_by_user_id: ID;
  created_at: string;
  updated_at: string;
}

export interface ChainConditionExplanation {
  rule_id: ID;
  field: string;
  operator: ConditionOperator;
  value: string | number | boolean | Array<string | number | boolean> | null;
  actual: string | number | boolean | null;
  text: string;
}

export interface ChainRequirementResponse {
  id: ID;
  instance_id: ID;
  step_id: ID;
  required_role_id: ID;
  required_role_name: string;
  sequence_order: number;
  is_base_requirement: boolean;
  triggered_by_rule_ids: ID[];
  condition_explanations: ChainConditionExplanation[];
  explanation: string | null;
  status: ChainRequirementStatus;
  counts_toward_completion: boolean;
  superseded_at: string | null;
  acted_by_user_id: ID | null;
  acted_by_label: string | null;
  acted_as_role_id: ID | null;
  delegated_from_user_id: ID | null;
  acted_at: string | null;
  comment: string | null;
  is_unfulfillable: boolean;
  eligible_user_count: number;
  can_decide: boolean;
  blocked_by_sequence: boolean;
  materialized_at: string;
}

export interface ChainInstanceStep {
  step_id: ID;
  step_key: string;
  name: string;
  sequence_order: number;
  approval_mode: ChainApprovalMode;
  is_current: boolean;
  is_complete: boolean;
  is_blocked: boolean;
  requirements: ChainRequirementResponse[];
}

export interface ChainBlockingEntry {
  requirement_id: ID;
  step_id: ID;
  step_key: string;
  required_role_id: ID;
  required_role_name: string;
  sequence_order: number;
  org_unit_id: ID;
  org_unit_name: string;
}

export interface ChainHistoryEntry {
  id: ID;
  instance_id: ID;
  step_id: ID | null;
  requirement_id: ID | null;
  action: ChainHistoryAction;
  acted_by_user_id: ID | null;
  acted_by_label: string | null;
  acted_as_role_id: ID | null;
  acted_as_role_name: string | null;
  delegated_from_user_id: ID | null;
  delegated_from_label: string | null;
  comments: string | null;
  before_json: unknown | null;
  after_json: unknown | null;
  acted_at: string;
}

export interface ChainInstanceDetailResponse {
  instance: ChainInstanceSummary;
  steps: ChainInstanceStep[];
  blocking: ChainBlockingEntry[];
  blocking_visible: boolean;
  can_recalculate: boolean;
  history: ChainHistoryEntry[];
}

export interface ChainBlockedResponse {
  instance_id: ID;
  blocking: ChainBlockingEntry[];
}

// ---------------------------------------------------------------------------
// Counterparty revisions — their returned version against the one we sent
// ---------------------------------------------------------------------------

export type RevisionKind = "changed" | "added" | "removed" | "reverted" | "countered" | "ours";
export type RevisionDecision = "open" | "accepted" | "kept" | "countered" | "agreed";

export interface RevisionChange {
  id: ID;
  seq: number;
  label: string | null;
  kind: RevisionKind;
  /** A difference their Word file never marked as a tracked change. */
  unmarked: boolean;
  our_text: string | null;
  their_text: string | null;
  parts: ["=" | "-" | "+", string][];
  decision: RevisionDecision;
  counter_text: string | null;
  decided_at: ISODateTime | null;
  playbook: { id: ID; severity: string; issue: string; suggested_fix: string | null }[];
  carried: { id: ID; body: string; still_there: boolean }[];
}

export interface RevisionRound {
  id: ID;
  contract_id: ID;
  round_number: number;
  base_version_id: ID;
  revision_version_id: ID;
  status: "open" | "closed";
  outcome: "agreed" | "counter" | null;
  outcome_version_id: ID | null;
  tracked: boolean;
  changes: RevisionChange[];
  open: number;
  pushed_back: number;
  created_at: ISODateTime | null;
  note?: string | null;
}

// A clause of the contract's current version (GET /contracts/{id}/clauses).
export interface ContractClause {
  id: ID;
  parent_id: ID | null;
  seq: number;
  type: string;
  level: number;
  number: string | null;
  page: number | null;
  title: string;
  text: string;
}

// ---- Drafting templates ------------------------------------------------------
export type TemplateSource = "default" | "text" | "docx" | "pdf" | "scan";
export type TemplateStatusState =
  | "passes" | "has_findings" | "checking" | "out_of_date"
  | "partly_checked" | "couldnt_check" | "never_checked" | "no_playbook";
export type TemplateCheckTrigger =
  | "saved" | "uploaded" | "restored" | "reset" | "type_created" | "type_reactivated"
  | "playbook_published" | "playbook_changed" | "manual" | "check_all" | "retry" | "sample";
export type TemplateCheckState = "queued" | "running" | "completed" | "failed" | "superseded";
export type TemplateCheckError =
  | "ai_unavailable" | "cost_cap" | "no_rules" | "no_playbook" | "unfillable" | "wording_changed" | "interrupted";
export type FindingSeverity = "low" | "medium" | "high" | "critical";
export type TemplatePlace = "body" | "table" | "header" | "footer" | "text_box" | "footnote" | "endnote";

export interface TemplateBinding { form_key: string; form_name: string; agreement_kind: string | null; label: string; }
export interface TemplatePlaybookRef {
  id: string;
  name: string;
  version_id: string | null;       // its latest published version (null when it has none)
  version_number: number | null;
  pinned: boolean;                 // false = today's name match, locked at the template's first check or draft
  available: boolean;              // false = deleted, or no published version
}
export interface TemplateFileRef { id: string; filename: string; mime_type: string; size_bytes: number; }

export interface TemplateCheckSummary {
  id: string;
  state: TemplateCheckState;
  trigger: TemplateCheckTrigger;
  unsaved: boolean;
  template_version: number;
  playbook_name: string | null;
  playbook_version_number: number | null;
  finding_count: number | null;        // null until completed
  highest_severity: FindingSeverity | null;
  text_was_truncated: boolean | null;
  error_code: TemplateCheckError | null;
  error_message: string | null;        // plain words
  requested_by: string | null;         // display name of the person
  on_behalf: boolean;                  // true = the system, on behalf of requested_by
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface TemplateCheckFinding {
  index: number;                       // position in the check; what applied_findings names
  rule_index: number | null;
  clause_type: string;
  severity: FindingSeverity;
  issue: string;
  quote: string | null;                // as the review quoted it (filled text)
  quote_template: string | null;       // the same with sample values turned back into {codes}
  suggested_fix: string | null;
  suggested_fix_template: string | null;
  suggestion_is_wording: boolean;      // false = advice, never applied
  approval_required: boolean;
}

export interface TemplateCheck extends TemplateCheckSummary {
  template_key: string;
  trigger_detail: Record<string, unknown> | null;
  wording_sha256: string;
  playbook_id: string | null;
  playbook_version_id: string | null;
  rule_count: number | null;
  findings: TemplateCheckFinding[];
  summary: string | null;
  text_length: number | null;
  read_length: number | null;
}

export interface TemplateStatus {
  state: TemplateStatusState;
  label: string;                       // "Has findings"
  reason: string;                      // "2 findings, highest High."
  finding_count: number | null;
  highest_severity: FindingSeverity | null;
  changed: "wording" | "playbook" | "both" | null;   // out_of_date only
  error_code: TemplateCheckError | null;             // couldnt_check only
  results_vary: boolean;
  decided_by: TemplateCheckSummary | null;
  last_completed: TemplateCheckSummary | null;
  active_check: TemplateCheckSummary | null;
}

// Mirrors DraftingTemplateSummaryOut.standard exactly
export interface TemplateStandard {
  revision: string;          // "014"
  updated_on: string;        // "2026-10-27"
  wording_behind: boolean;
  playbook_behind: boolean;
}

export interface TemplateStandardAdopt { note?: string | null; }

export interface DraftingTemplateSummary {
  key: string;
  name: string;
  label: string;
  contract_type: string;
  binding: TemplateBinding;
  playbook: TemplatePlaybookRef | null;   // the playbook that reviews its drafts (null = none)
  shipped: boolean;
  active: boolean;
  source: TemplateSource;
  version: number;                        // 0 = shipped wording, never saved
  original_filename: string | null;
  updated_at: string | null;
  updated_by: string | null;
  editable: boolean;                      // false for a Word-based template (FR-40)
  status: TemplateStatus;
  standard: TemplateStandard | null;
}

export interface DraftingTemplatePlaceholder { name: string; label: string; about: string; sample: string; }
export interface TemplateFieldUse { name: string; label: string; place: TemplatePlace; count: number; }

export interface DraftingTemplate extends DraftingTemplateSummary {
  body: string;
  default_body: string | null;            // null for a type that was not shipped
  placeholders: DraftingTemplatePlaceholder[];
  fields: TemplateFieldUse[];
  original_file: TemplateFileRef | null;
}

export interface AppliedFinding { check_id: string; finding_index: number; clause_type: string; severity: FindingSeverity; }

export interface DraftingTemplateVersion {
  version: number;
  note: string | null;
  source: TemplateSource;
  is_default: boolean;
  body: string;
  created_at: string | null;              // null for the synthetic version 0
  created_by: string | null;
  original_file: TemplateFileRef | null;
  applied_findings: AppliedFinding[];
  restored_from_version: number | null;
  ocr_confirmed_by: string | null;
  ocr_confirmed_at: string | null;
  checks: TemplateCheckSummary[];
}

export interface TemplateSavePayload {
  body: string;
  note?: string;
  expected_version: number;
  applied_findings?: { check_id: string; finding_index: number }[];
  acknowledge_missing_parties?: boolean;
}
export interface TemplateVersionAction { note?: string; expected_version: number; }
export interface TemplatePlaybookChange { playbook_id: string; note?: string; }
export interface TemplateMutationResult { template: DraftingTemplate; changed: boolean; check: TemplateCheckSummary | null; }
export interface CheckAllResult {
  started: { key: string; check_id: string }[];
  skipped: { key: string; reason: "checking" | "no_playbook" }[];
}

// Phase 1 (playbooks, for Change playbook) / Phase 2 (bindings, for New template type)
export interface TemplateBindingOption {
  form_key: string;
  agreement_kind: string | null;
  label: string;
  contract_type: string;
  held_by: { key: string; name: string } | null;
  suggested_playbook: { id: string; name: string } | null;   // today's name match; preselect only
}
export interface TemplateTypeOptions { bindings: TemplateBindingOption[]; playbooks: { id: string; name: string; version_number: number }[]; }

// Intake — POST /intake/requests/{id}/draft-contract
export interface DraftContractResult extends IntakeRequest { template_notice: string | null; }

// 009 — approve on the request page. Mirrors plan.md's interface freeze exactly.
export type ApprovalView = "general" | "finance" | "legal";
export type ApprovalFactSource = "verified" | "extracted" | "requester-stated";
export type ApprovalFactKey =
  | "value" | "term" | "payment_terms" | "liability" | "renewal"
  | "playbook_risk" | "indemnity" | "termination" | "governing_law" | "non_standard"
  | "overall_risk" | "top_issues";
export interface ApprovalFact {
  key: ApprovalFactKey;
  label: string;
  value: string | null;              // null → render "Not available"
  source: ApprovalFactSource | null; // null iff value is null
  quote: boolean;                    // clause wording: render as quoted text
}
export interface ApprovalSummary {
  request_id: ID;
  contract_id: ID | null;
  approval_request_id: ID | null;
  profile: ApprovalView;
  fields: ApprovalFact[];
  open_risk: { critical: number; high: number };
}
export interface ApprovalDecisionEntry {
  approver_user_id: ID;
  approver_name: string | null;
  decision: "approve" | "reject";
  comment: string | null;
  decided_at: string;
}
/** The decision route's 422 when open critical/high risks were not acknowledged (exact server text). */
export const RISK_ACK_REQUIRED_MESSAGE = "Open critical or high risks must be acknowledged before approving";

// GET /intake/requests/{id}/activity — the request's and its contract's history, already in plain words.
export interface RequestActivityItem {
  id: string; // opaque React key; never displayed
  at: string; // ISO-8601 with offset
  sentence: string;
  who: string; // a person's name, "AI", "Aegis" or "Counterparty"
  source: "request" | "contract";
  tone: "ai" | "stage" | "done" | "plain";
  system: boolean; // hidden until "Show system details"
}
/** A comment on an intake request itself (GET/POST /intake/requests/{id}/comments). */
export interface RequestComment {
  id: string;
  request_id: string;
  body: string;
  visibility: string;
  author_user_id: string | null;
  author: string | null;
  created_at: string;
}

export interface RequestActivity {
  items: RequestActivityItem[]; // newest first, at most 500
  truncated: boolean;
}

// GET /intake/requests/{id}/counterparty — only what this viewer may see.
export interface CounterpartyContractItem {
  id: ID;
  title: string;
  contract_type: string | null;
  stage: string; // Contract.lifecycle_stage
  value: number | null;
  currency: string | null;
  created_at: string;
  ended: boolean; // closed, archived or past its expiry date
}
export interface CounterpartyRequestItem {
  id: ID;
  ref: string;
  type_label: string;
  status: string; // IntakeStatus value
  date: string | null;
}
export interface RequestCounterparty {
  name: string | null;
  summary: { contracts: number; active: number; requests: number };
  note: string | null;
  contracts: CounterpartyContractItem[]; // live first, then ended; newest first; at most 100
  requests: CounterpartyRequestItem[]; // newest first; at most 100
}

// ---- Contract type (012) ----------------------------
export interface ContractTypeOption {
  value: string;
  label: string;
}
export interface TypeNeededItem {
  id: ID;
  title: string;
  counterparty_name: string | null;
  stage: ContractLifecycleStage;
  contract_type: string | null;
  suggested_type: string | null;
}
export interface TypeNeededList {
  items: TypeNeededItem[];
  truncated: boolean;
}

// ---- Notices: Search names (plan Addendum A1) ----
export interface SearchNamesEntity { id: string; name: string; aliases: string[]; updated_at: string }
export interface AliasSuggestion { name: string; source: "rule" | "ai" | "court"; kind: AliasKind; note: string | null; preselected: boolean }
export interface AliasSuggestions { entity_id: string; suggestions: AliasSuggestion[]; ai_available: boolean; ai_message: string | null }
export interface SearchNamesSaved { entity: SearchNamesEntity; added: string[]; removed: string[] }

export interface NoticeWorkflowStep {
  id: string; name: string; kind: "system" | "task" | "approval"; notice_step: NoticeStepKey | null;
  state: NoticeStepState; who: string | null; done_at: ISODateTime | null; due_at: ISODateTime | null;
  note: string | null;
}
export interface NoticeWorkflowNow {
  step_id: string; action: NoticeNowAction | null; can_act: boolean;
  needed: string | null; pending: string | null; blocked: string | null;
}
export interface NoticeWorkflowView {
  workflow_id: ID | null; workflow_name: string | null; steps: NoticeWorkflowStep[]; in_court: boolean;
  now: NoticeWorkflowNow | null;
}
export type NoticeTrigger = "opened" | "hearing_upcoming" | "order_direction" | "ruling_against" | "settlement_offer";
export interface StepCompleteRequest {
  decision?: "done" | "approve" | "reject"; note?: string | null;
  run_id?: string | null; choice?: string | null;
}
export interface RunStep extends NoticeWorkflowStep { options: string[] | null; choice: string | null }
export interface NoticeRun {
  id: ID; trigger: NoticeTrigger; workflow_name: string | null; anchor_date: ISODate | null;
  label: string; status: "open" | "done" | "cancelled"; steps: RunStep[]; now: NoticeWorkflowNow | null;
}
export interface ActionItem {
  notice_id: ID; title: string; run_id: string | null; step_id: string; step_name: string;
  kind: "task" | "decision" | "approval"; due_at: ISODateTime | null; overdue: boolean;
  trigger: NoticeTrigger; can_act: boolean;
}
export interface SettlementOfferRequest { received_on: ISODate; note?: string | null }
export interface StepCompleteRequest { decision?: "done" | "approve" | "reject"; note?: string | null }

export interface AttachmentIn { filename: string; mime_type: string; content_b64: string }
export interface LegalRequestCreate { need: LegalNeed; note?: string | null; needed_by?: ISODate | null; attachments?: AttachmentIn[] }
export interface NoticeLegalRequest {
  id: ID; ref: string; subject: string | null; need: LegalNeed | null; needed_by: ISODate | null;
  status: string; stage: string; step: string | null; owner: NamedRef | null; submitted_at: ISODateTime;
}
export interface NoticeLegalRequests { items: NoticeLegalRequest[]; workflow_name: string | null; workflow_steps: string[] }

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

export interface CaseListParams {
  state?: "active" | "history"; legal_entity_id?: ID; raised_by?: NoticeRaisedBy;
  court_status?: CourtStatus;
  /** "none" = not set */
  department?: string;
  risk?: NoticeRisk | "none"; court?: string; age?: "lt1" | "1to2" | "2to5" | "5plus" | "unknown";
  /** history: decided inside it */
  period?: NoticePeriod;
  mine?: boolean; team?: boolean; waiting_on_me?: boolean; blocked?: boolean;
  no_owner?: boolean; no_counsel?: boolean; outcome_missing?: boolean; to_review?: boolean;
  q?: string; sort?: "hearing" | "last_move" | "title" | "filed" | "decided" | "risk"; desc?: boolean;
  page?: number; page_size?: number;
}
export interface CaseRow {
  id: ID; ref: string; title: string; source: NoticeSource; raised_by: NoticeRaisedBy; legal_entity: NamedRef | null;
  case_number: string | null; court_name: string | null; next_hearing_date: ISODate | null; case_status: string | null;
  confirmation: { by: "auto" | "person" | "paper"; person: NamedRef | null; score: number | null; at: ISODateTime };
  workflow: { step_name: string | null; step_index: number | null; steps_total: number; who: string | null; blocked: string | null } | null;
  paper: { state: "received" | "awaiting" | "ours_sent" | "none"; date: ISODate | null };
  orders: number; orders_downloaded: number; status: NoticeStatus; closure_reason: NoticeClosureReason | null;
  court_status: CourtStatus; court_data_stale: boolean; stage: string | null; last_move: ISODate | null;
  decided_on: ISODate | null; department: string | null; risk: NoticeRisk | null; our_counsel: string | null;
  owner: NamedRef | null; last_outcome: HearingOutcome | null; outcomes_due: number /* int */; to_review: number /* int */;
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

// ---- Notices for the legal team (plan Addendum A5.10 / A5.11, P1) ----
export type NoticeRisk = "high" | "medium" | "low";
export type HearingOutcome = "adjourned" | "part_heard" | "reserved" | "not_reached" | "order_passed" | "decided" | "moved" | "other";
export type RulingResult = "in_favour" | "against" | "partly" | "neutral";
export type NoticePeriod = "30d" | "90d" | "1y" | "all";
export type CourtStatus = "hearing_scheduled" | "awaiting_update" | "no_date" | "stale" | "decided_to_close" | "pre_court" | "closed";
export type NoticeScope = "mine" | "team" | "all";

export interface WeekParams { scope?: NoticeScope; period?: NoticePeriod }
export interface DiaryItem {
  notice_id: ID; title: string; date: ISODate; kind: "hearing" | "deadline";
  hearing_id: ID | null; deadline_label: string | null; overdue: boolean;
  court_name: string | null; case_number: string | null; stage: string | null; purpose: string | null;
  owner: NamedRef | null; risk: NoticeRisk | null; department: string | null;
  last_outcome: HearingOutcome | null; court_status: CourtStatus; court_data_stale: boolean;
  raised_by: NoticeRaisedBy; our_counsel: string | null;
}
export interface OutcomeDue {
  notice_id: ID; hearing_id: ID; title: string; hearing_date: ISODate;
  court_name: string | null; purpose: string | null; owner: NamedRef | null;
  suggested_next_date: ISODate | null; court_business: string | null;
  can_record: boolean;
}
export interface CourtUpdate {
  id: ID; notice_id: ID; title: string; kind: "order" | "status" | "stage" | "decided";
  field: string; old_value: unknown; new_value: unknown; at: ISODateTime;
  source: "change" | "record"; can_review: boolean;
  reviewed_at: ISODateTime | null; reviewed_by: NamedRef | null; review_note: string | null;
}
export interface CountRow { key: string | null; label: string; count: number /* int */ }
export interface WeekMetrics {
  status: Record<CourtStatus, number>;
  department: CountRow[]; risk: CountRow[]; side: Record<NoticeRaisedBy, number>;
  period: Record<"new" | "heard" | "rulings" | "decided", number>;
}
export interface CourtData { sync_on: boolean; last_checked_at: ISODateTime | null; stale_cases: number /* int */ }
export interface NoticeWeek {
  today: ISODate; scope: NoticeScope; period: NoticePeriod;
  diary: DiaryItem[]; diary_total: number /* int */;
  outcomes_due: OutcomeDue[]; outcomes_due_total: number /* int */;
  recent: CourtUpdate[]; recent_total: number /* int */;
  metrics: WeekMetrics; court_data: CourtData;
  actions: ActionItem[]; actions_total: number /* int */;
}
export interface FixSection {
  key: "outcome_missing" | "no_owner" | "no_department" | "no_risk" | "no_counsel" | "orders_not_downloaded"
    | "court_stale" | "found_to_review";
  count: number /* int */;
}
export interface FixList { sections: FixSection[] }
export interface Hearing {
  id: ID; hearing_date: ISODate; source: "court" | "person"; purpose: string | null;
  outcome: HearingOutcome | null; result: RulingResult | null; next_date: ISODate | null; note: string | null;
  recorded_by: NamedRef | null; recorded_at: ISODateTime | null; outcome_due: boolean;
}
export interface HearingList {
  upcoming: Hearing[]; past: Hearing[]; record_history: Record<string, unknown>[];
  can_record: boolean; can_add: boolean;
}
export interface HearingCreate { hearing_date: ISODate; purpose?: string | null }
export interface OutcomeRequest {
  outcome: "adjourned" | "part_heard" | "reserved" | "not_reached" | "order_passed" | "decided" | "other";
  /** required for order_passed / decided */
  result?: RulingResult | null;
  /** must be after hearing_date */
  next_date?: ISODate | null; note?: string | null;
}
export interface ReviewUpdatesRequest { change_ids?: ID[] | null; note?: string | null }
export interface BulkRequest {
  notice_ids: ID[]; action: "set_department" | "set_risk" | "reassign" | "review_updates";
  department?: string | null; risk?: NoticeRisk | null; owner_user_id?: ID | null; team_id?: ID | null; note?: string | null;
}
export interface BulkFailure { notice_id: ID; reason: string }
export interface BulkResult { done: ID[]; failed: BulkFailure[] }

// ---- Portfolio, quarterly report, department (plan A5.16-A5.20, P3) ----
export interface MatrixRow { department: string | null; high: number /* int */; medium: number /* int */; low: number /* int */; none: number /* int */ }
export interface TrendRow {
  quarter: string; new: number /* int */; decided: number /* int */; in_favour: number /* int */; against: number /* int */;
  partly: number /* int */; neutral: number /* int */; not_recorded: number /* int */;
}
export interface Portfolio {
  period: NoticePeriod; matrix: MatrixRow[]; by_entity: CountRow[]; by_court: CountRow[];
  high_risk: CaseRow[]; decisions: ActionItem[]; trend: TrendRow[]; quality: FixSection[];
}
export interface QuarterlyDecision { notice_id: ID; title: string; step: string; choice: string; by: string; at: ISODateTime }
export interface QuarterlyReport {
  quarter: string; start: ISODate; end: ISODate; matrix: MatrixRow[]; by_court: CountRow[]; by_entity: CountRow[];
  new: number /* int */; decided: number /* int */; rulings: Record<RulingResult, number>;
  high_risk: CaseRow[]; decisions: QuarterlyDecision[];
}
export interface DeptViewer { id: ID; user: NamedRef; department: string }
export interface DeptViewerCreate { user_id: ID; department: string }
export interface NoticeDepartmentView { cases: CaseRow[]; actions: ActionItem[] }
