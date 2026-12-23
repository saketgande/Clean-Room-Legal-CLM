// Typed endpoint functions, grouped by backend module.
import { apiFetch, apiDownload, apiBlob } from "./api";
import type {
  RequestSummary,
  ContractTypeOption,
  TypeNeededList,
  AdminSetting,
  CheckAllResult,
  DraftContractResult,
  DraftingTemplate,
  DraftingTemplateSummary,
  DraftingTemplateVersion,
  TemplateCheck,
  TemplateMutationResult,
  TemplatePlaybookChange,
  TemplateStandardAdopt,
  TemplateSavePayload,
  TemplateTypeOptions,
  TemplateVersionAction,
  AiUsageSummary,
  AiUsageTraffic,
  ApprovalChainStep,
  ApprovalRequest,
  ApprovalSummary,
  ApprovalReviewContext,
  ApproverBrief,
  AssistantMessage,
  AssistantRunSummary,
  AssistantRun,
  AssistantSession,
  BrainQuery,
  BrainSearchResponse,
  BrainScope,
  ClauseSearchResult,
  ConfigStatus,
  ContractActivityResponse,
  ContractClause,
  ContractEditResponse,
  ContractComment,
  ContractParty,
  ContractResponse,
  ContractRiskSummary,
  CounterpartyOption,
  CounterpartyState,
  ExternalComment,
  Workflow,
  WorkflowRun,
  LifecycleRow,
  LifecycleStage,
  SignerOption,
  ExternalShareView,
  ContractDeviation,
  ReviewHistoryVersion,
  DraftIssueFixesResponse,
  IssueFixJob,
  ReviewRetryResponse,
  ReviewStatusResponse,
  VersionDiffResponse,
  ContractShareCreateResponse,
  ContractShareResponse,
  ContractStageHistoryResponse,
  ContractTextSearchResult,
  ContractTextSnapshotResponse,
  ContractUploadResponse,
  ContractVersionResponse,
  ContractLifecycleStage,
  JobCounts,
  JobRun,
  JobStatus,
  LifecycleOptionsResponse,
  Notification,
  NoticeSummary,
  Obligation,
  ObligationSummary,
  OrganizationResponse,
  BuildChatResponse,
  ExtractedDoc,
  PlaybookDraftRule,
  PlaybookInsights,
  PlaybookResponse,
  PlaybookRuleResponse,
  PlaybookRunDetailResponse,
  PlaybookRunResponse,
  PlaybookVersionResponse,
  RegistrationResponse,
  RenewalEvent,
  RevisionRound,
  RenewalRecommendation,
  SignatureRecipient,
  SignatureRequest,
  TabularReview,
  TabularReviewChat,
  TabularReviewDetail,
  TokenResponse,
  UserInvitationResponse,
  UserResponse,
  RoleResponse,
  PermissionInfo,
  GrantResponse,
  WallResponse,
  AuthorityGrantResponse,
  Prompt,
  PromptVersion,
  PromptUsage,
  IntakeRequest,
  IntakeRequestCreateResult,
  IntakeApprovalRung,
  IntakeTask,
  IntakeHandoff,
  RequestActivity,
  RequestComment,
  RequestCounterparty,
  IntakeAssignee,
  IntakeMyWork,
  IntakeSlaLegs,
  IntakeSlaOps,
  IntakeTeam,
  IntakeDocument,
  IntakeDraft,
  RequestFormDef,
  IntakeApprovalPreview,
  LegalEntity,
  Counterparty,
  Trademark,
  SearchRunUpdatePayload,
  TrademarkActivityEntry,
  TrademarkByRequest,
  TrademarkPostFilingPayload,
  TrademarkResponsePayload,
  TrademarkCreatePayload,
  TrademarkDecisionPayload,
  TrademarkFilingPayload,
  TrademarkSearchRun,
  TrademarkSearchRunDetail,
  TrademarkUpdatePayload,
  IntakeSubmitPayload,
  TrademarkDashboardMetrics,
  RenewalCalendarEntry,
  PortfolioRenewalsResponse,
  TrademarkSummary,
  TrademarkComment,
  TrademarkCommentCreate,
  SearchSimilarRequest,
  SearchSimilarResponse,
  RevealWebResultsResponse,
  UploadDocumentResponse,
  ExtractRequest,
  ExtractResponse,
  IngestRequest,
  IngestResponse,
  IntegrationStatusResponse,
  IntegrationTestResponse,
  ClassSuggestionRequest,
  ClassSuggestionResponse,
  ExplainConflictRequest,
  ExplainConflictResponse,
  PortfolioDigestResponse,
  PortfolioStatsResponse,
  TrademarkFromIntakeRequest,
  OrgUnitResponse,
  OrgUnitDeleteResponse,
  RoleGrantResponse,
  DelegationResponse,
  DelegationEligibilityEntry,
  MenuTreeResponse,
  MyScreenAccessResponse,
  ActionLevelResponse,
  ScreenResponse,
  ScreenGrantResponse,
  ScreenGrantCreate,
  ScreenGrantUpdate,
  ConditionFieldCatalogResponse,
  ConditionExpression,
  ChainDefinitionResponse,
  ChainStepResponse,
  ChainStepRuleResponse,
  ChainInstanceSummary,
  ChainInstanceDetailResponse,
  ChainBlockedResponse,
  ChainHistoryEntry,
  ChainInstanceStatus,
  ChainApprovalMode,
  ChainStepType,
  CourtAdminOverview,
  CourtRefreshStaleResult,
  CourtCandidate,
  CourtFactsRequest,
  CourtHistory,
  CourtOrder,
  CourtPanel,
  CourtProviderStatus,
  CourtRefreshResponse,
  CourtRun,
  CourtSearchRequest,
  CourtSettingsPatch,
  DeadlinePreview,
  DeadlinePreviewRequest,
  ISODate,
  ID,
  NoticeAssignees,
  NoticeCategory,
  NoticeCategoryCreate,
  NoticeCategoryPatch,
  NoticeDetail,
  SettlementOfferRequest,
  NoticeListParams,
  CaseListParams,
  WeekParams, NoticePeriod, Portfolio, QuarterlyReport, NoticeDepartmentView, DeptViewer, DeptViewerCreate, NoticeWeek, FixList, HearingList, HearingCreate, OutcomeRequest, ReviewUpdatesRequest, BulkRequest, BulkResult,
  CaseListResponse,
  WorkflowListParams,
  WorkflowListResponse,
  DocumentPatch,
  DiscoveryStart,
  DiscoveryParams,
  DiscoveryResponse,
  IdentifiedCase,
  DecisionRequest,
  ConfirmResult,
  ThresholdPair,
  IdentificationSettings,
  IdentificationSettingsPatch,
  NoticeListResponse,
  NoticeOutgoingCreate,
  NoticePatch,
  NoticeReceivedVia,
  NoticeReviewSubmit,
  NoticeRoutingRule,
  NoticeRoutingRuleCreate,
  NoticeRoutingRulePatch,
  NoticeEntitiesOverview,
  NoticeLegalRequests,
  NoticeLegalRequest,
  LegalRequestCreate,
  StepCompleteRequest,
  ReassignRequest,
  ResponseRecord,
  SearchNamesEntity,
  AliasSuggestions,
  SearchNamesSaved,
} from "./types";

const qs = (params: Record<string, unknown>) => {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
};

// ---- Auth ----------------------------------------------------------------
export const authApi = {
  login: (email: string, password: string) =>
    apiFetch<TokenResponse>("/auth/login", {
      method: "POST",
      body: { email, password },
      noRetry: true,
    }),
  register: (email: string, full_name: string, password: string, message?: string) =>
    apiFetch<RegistrationResponse>("/auth/register", {
      method: "POST",
      body: { email, full_name, password, message },
      noRetry: true,
    }),
  setupFirstAdmin: (payload: {
    setup_token: string;
    organization_name: string;
    organization_slug: string;
    allowed_domains?: string[];
    email: string;
    full_name: string;
    password: string;
  }) =>
    apiFetch<UserResponse>("/auth/setup/first-admin", {
      method: "POST",
      body: payload,
      noRetry: true,
    }),
  me: () => apiFetch<UserResponse>("/auth/me"),
  // The refresh token is read by the backend from the HttpOnly cookie; no
  // need (and no way) to pass it from JS. The optional body field is kept
  // for legacy clients that haven't migrated yet.
  logout: (refresh_token?: string) =>
    apiFetch<void>("/auth/logout", {
      method: "POST",
      body: refresh_token ? { refresh_token } : {},
    }),
  switchRole: (role_id?: string, role_name?: string) =>
    apiFetch<UserResponse>("/auth/active-role", {
      method: "POST",
      body: { role_id, role_name },
    }),
  acceptInvitation: (token: string, full_name: string, password: string) =>
    apiFetch<TokenResponse>("/auth/invitations/accept", {
      method: "POST",
      body: { token, full_name, password },
      noRetry: true,
    }),
};

// ---- Roles (custom RBAC role management) ---------------------------------
export const rolesApi = {
  list: () => apiFetch<RoleResponse[]>("/roles"),
  permissions: () => apiFetch<PermissionInfo[]>("/roles/permissions"),
  create: (payload: {
    name: string;
    description?: string | null;
    permissions: string[];
  }) => apiFetch<RoleResponse>("/roles", { method: "POST", body: payload }),
  update: (
    id: string,
    payload: {
      name?: string;
      description?: string | null;
      permissions?: string[];
      allows_hierarchy_rollup?: boolean;
    },
  ) => apiFetch<RoleResponse>(`/roles/${id}`, { method: "PATCH", body: payload }),
  remove: (id: string) =>
    apiFetch<void>(`/roles/${id}`, { method: "DELETE" }),
  setUserRoles: (
    userId: string,
    payload: { role_ids: string[]; active_role_id?: string | null },
  ) =>
    apiFetch<UserResponse>(`/roles/user/${userId}`, {
      method: "PUT",
      body: payload,
    }),
  setUserClearance: (userId: string, clearance: string) =>
    apiFetch<UserResponse>(`/roles/user/${userId}/clearance`, {
      method: "PUT",
      body: { clearance },
    }),
};

// ---- Authority (Delegation of Authority / ABAC action gate) ---------------
export const authorityApi = {
  list: () => apiFetch<AuthorityGrantResponse[]>("/authority-grants"),
  create: (payload: {
    principal_type: "user" | "role";
    principal_id: string;
    action: "contract:approve" | "contract:sign";
    max_value?: number | null;
    currency?: string | null;
    allowed_contract_types?: string[];
    allowed_jurisdictions?: string[];
    max_risk_band?: string | null;
    delegated_by_user_id?: string | null;
    note?: string | null;
    valid_until?: string | null;
  }) =>
    apiFetch<AuthorityGrantResponse>("/authority-grants", {
      method: "POST",
      body: payload,
    }),
  revoke: (id: string) =>
    apiFetch<void>(`/authority-grants/${id}`, { method: "DELETE" }),
};

// ---- Ethical walls (conflict-of-interest screens / deny-override) ---------
export const wallsApi = {
  list: () => apiFetch<WallResponse[]>("/ethical-walls"),
  create: (payload: {
    name: string;
    reason?: string | null;
    scope_type: "contract";
    scope_id: string;
    principals: { principal_type: "user" | "role"; principal_id: string }[];
  }) => apiFetch<WallResponse>("/ethical-walls", { method: "POST", body: payload }),
  update: (
    id: string,
    payload: {
      name?: string;
      reason?: string | null;
      active?: boolean;
      principals?: { principal_type: "user" | "role"; principal_id: string }[];
    },
  ) => apiFetch<WallResponse>(`/ethical-walls/${id}`, { method: "PATCH", body: payload }),
  remove: (id: string) =>
    apiFetch<void>(`/ethical-walls/${id}`, { method: "DELETE" }),
};

// ---- Org units (org-unit hierarchy tree, admin-gated CRUD) ---------------
export const orgUnitsApi = {
  list: (params?: { include_deleted?: boolean }) =>
    apiFetch<OrgUnitResponse[]>(`/org-units${qs(params ?? {})}`),
  create: (payload: { name: string; parent_id: string | null }) =>
    apiFetch<OrgUnitResponse>("/org-units", { method: "POST", body: payload }),
  update: (
    id: string,
    payload: { name?: string; parent_id?: string | null },
  ) => apiFetch<OrgUnitResponse>(`/org-units/${id}`, { method: "PATCH", body: payload }),
  remove: (id: string) =>
    apiFetch<OrgUnitDeleteResponse>(`/org-units/${id}`, { method: "DELETE" }),
};

// ---- Role grants (scoped role assignment at an org unit) ------------------
export const roleGrantsApi = {
  list: (params?: { user_id?: string; org_unit_id?: string; include_revoked?: boolean }) =>
    apiFetch<RoleGrantResponse[]>(`/role-grants${qs(params ?? {})}`),
  create: (payload: {
    user_id: string;
    role_id: string;
    org_unit_id: string;
    valid_from?: string | null;
    valid_to?: string | null;
  }) => apiFetch<RoleGrantResponse>("/role-grants", { method: "POST", body: payload }),
  revoke: (id: string) =>
    apiFetch<void>(`/role-grants/${id}`, { method: "DELETE" }),
};

// ---- Delegations (self-service temporary access hand-off) -----------------
export const delegationsApi = {
  list: (direction: "mine" | "received" | "all" = "mine") =>
    apiFetch<DelegationResponse[]>(`/delegations${qs({ direction })}`),
  eligibility: (delegatorUserId?: string) =>
    apiFetch<DelegationEligibilityEntry[]>(
      `/delegations/eligibility${qs({ delegator_user_id: delegatorUserId })}`,
    ),
  create: (payload: {
    delegator_user_id?: string | null;
    delegate_user_id: string;
    role_id?: string | null;
    org_unit_id?: string | null;
    start_date: string;
    end_date: string;
  }) => apiFetch<DelegationResponse>("/delegations", { method: "POST", body: payload }),
  revoke: (id: string) =>
    apiFetch<DelegationResponse>(`/delegations/${id}/revoke`, { method: "POST" }),
};

// ---- Menu (dynamic nav tree + own resolved screen access) -----------------
export const menuApi = {
  tree: (params?: { org_unit_id?: string }) =>
    apiFetch<MenuTreeResponse>(`/menu-tree${qs(params ?? {})}`),
  myScreenAccess: (params?: { screen_code?: string; org_unit_id?: string }) =>
    apiFetch<MyScreenAccessResponse>(`/screen-access/me${qs(params ?? {})}`),
  actionLevels: () => apiFetch<ActionLevelResponse[]>("/action-levels"),
};

// ---- Screens (read-only structural catalog) --------------------------------
export const screensApi = {
  list: (params?: { module?: string }) =>
    apiFetch<ScreenResponse[]>(`/screens${qs(params ?? {})}`),
};

// ---- Screen access grants (admin: role -> screen -> action-level) ---------
export const screenAccessApi = {
  grants: (params?: {
    role_id?: string;
    screen_id?: string;
    org_unit_id?: string;
    include_revoked?: boolean;
  }) => apiFetch<ScreenGrantResponse[]>(`/screen-access/grants${qs(params ?? {})}`),
  createGrant: (payload: ScreenGrantCreate) =>
    apiFetch<ScreenGrantResponse>("/screen-access/grants", {
      method: "POST",
      body: payload,
    }),
  updateGrant: (id: string, payload: ScreenGrantUpdate) =>
    apiFetch<ScreenGrantResponse>(`/screen-access/grants/${id}`, {
      method: "PATCH",
      body: payload,
    }),
  revokeGrant: (id: string) =>
    apiFetch<void>(`/screen-access/grants/${id}`, { method: "DELETE" }),
};

// ---- Approval chains (condition-driven, materialized approval chains) -----
export const approvalChainsApi = {
  fields: (module?: string) =>
    apiFetch<ConditionFieldCatalogResponse>(`/approval-chains/fields${qs({ module })}`),
  definitions: (params?: { module?: string; include_inactive?: boolean }) =>
    apiFetch<ChainDefinitionResponse[]>(`/approval-chains/definitions${qs(params ?? {})}`),
  createDefinition: (payload: { name: string; module: string; version?: number; is_active?: boolean }) =>
    apiFetch<ChainDefinitionResponse>("/approval-chains/definitions", {
      method: "POST",
      body: payload,
    }),
  updateDefinition: (id: string, payload: { name?: string; is_active?: boolean }) =>
    apiFetch<ChainDefinitionResponse>(`/approval-chains/definitions/${id}`, {
      method: "PATCH",
      body: payload,
    }),
  deleteDefinition: (id: string) =>
    apiFetch<void>(`/approval-chains/definitions/${id}`, { method: "DELETE" }),
  // No dedicated GET-by-id exists for a single definition (plan.md's contract
  // only has GET /approval-chains/definitions returning the full list with
  // nested steps) — derive from the list, matching by id.
  steps: (definitionId: string) =>
    apiFetch<ChainDefinitionResponse[]>(
      `/approval-chains/definitions${qs({ include_inactive: true })}`,
    ).then((defs) => defs.find((d) => d.id === definitionId)?.steps ?? []),
  createStep: (
    definitionId: string,
    payload: {
      step_key: string;
      name: string;
      sequence_order: number;
      step_type?: ChainStepType;
      approval_mode?: ChainApprovalMode;
    },
  ) =>
    apiFetch<ChainStepResponse>(`/approval-chains/definitions/${definitionId}/steps`, {
      method: "POST",
      body: payload,
    }),
  updateStep: (
    stepId: string,
    payload: { name?: string; sequence_order?: number; approval_mode?: ChainApprovalMode },
  ) =>
    apiFetch<ChainStepResponse>(`/approval-chains/steps/${stepId}`, {
      method: "PATCH",
      body: payload,
    }),
  deleteStep: (stepId: string) =>
    apiFetch<void>(`/approval-chains/steps/${stepId}`, { method: "DELETE" }),
  // Likewise, rules are only ever returned nested under a step inside a
  // definition's step list — derive from the definitions list.
  rules: (stepId: string) =>
    apiFetch<ChainDefinitionResponse[]>(
      `/approval-chains/definitions${qs({ include_inactive: true })}`,
    ).then((defs) => {
      for (const def of defs) {
        const step = def.steps.find((s) => s.id === stepId);
        if (step) return step.rules;
      }
      return [];
    }),
  createRule: (
    stepId: string,
    payload: {
      is_base_requirement: boolean;
      condition_expression: ConditionExpression | null;
      required_role_id: string;
      sequence_order?: number;
      description?: string | null;
      is_active?: boolean;
    },
  ) =>
    apiFetch<ChainStepRuleResponse>(`/approval-chains/steps/${stepId}/rules`, {
      method: "POST",
      body: payload,
    }),
  updateRule: (
    ruleId: string,
    payload: Partial<{
      condition_expression: ConditionExpression | null;
      required_role_id: string;
      sequence_order: number;
      description: string | null;
      is_active: boolean;
    }>,
  ) =>
    apiFetch<ChainStepRuleResponse>(`/approval-chains/rules/${ruleId}`, {
      method: "PATCH",
      body: payload,
    }),
  deleteRule: (ruleId: string) =>
    apiFetch<void>(`/approval-chains/rules/${ruleId}`, { method: "DELETE" }),
  createInstance: (payload: {
    definition_id: string;
    module: string;
    module_record_id: string;
    org_unit_id?: string | null;
  }) =>
    apiFetch<ChainInstanceDetailResponse>("/approval-chains/instances", {
      method: "POST",
      body: payload,
    }),
  instances: (params?: {
    module?: string;
    module_record_id?: string;
    status?: ChainInstanceStatus;
    limit?: number;
    offset?: number;
  }) => apiFetch<ChainInstanceSummary[]>(`/approval-chains/instances${qs(params ?? {})}`),
  instance: (id: string) =>
    apiFetch<ChainInstanceDetailResponse>(`/approval-chains/instances/${id}`),
  decide: (
    instanceId: string,
    requirementId: string,
    payload: { decision: "approve" | "reject"; comment?: string | null },
  ) =>
    apiFetch<ChainInstanceDetailResponse>(
      `/approval-chains/instances/${instanceId}/requirements/${requirementId}/decision`,
      { method: "POST", body: payload },
    ),
  recalculate: (instanceId: string, payload: { reason?: string | null }) =>
    apiFetch<ChainInstanceDetailResponse>(
      `/approval-chains/instances/${instanceId}/recalculate`,
      { method: "POST", body: payload },
    ),
  history: (id: string) =>
    apiFetch<ChainHistoryEntry[]>(`/approval-chains/instances/${id}/history`),
  blocked: (id: string) =>
    apiFetch<ChainBlockedResponse>(`/approval-chains/instances/${id}/blocked`),
};

export const usersApi = {
  // List org users, optionally filtered by status (e.g. "pending_approval"
  // surfaces the in-domain self-registration queue for the admin UI).
  list: (params?: { status?: string }) => {
    const qs = params?.status ? `?status=${encodeURIComponent(params.status)}` : "";
    return apiFetch<UserResponse[]>(`/users${qs}`);
  },
  decideApproval: (
    userId: string,
    decision: "approve" | "reject",
    role_name = "member",
    reason?: string,
  ) =>
    apiFetch<UserResponse>(`/users/${userId}/approval`, {
      method: "POST",
      body: { decision, role_name, reason },
    }),
  listInvitations: () =>
    apiFetch<UserInvitationResponse[]>("/users/invitations"),
  createInvitation: (email: string, role_name = "member", expires_in_days = 7) =>
    apiFetch<UserInvitationResponse>("/users/invitations", {
      method: "POST",
      body: { email, role_name, expires_in_days },
    }),
  revokeInvitation: (id: string) =>
    apiFetch<UserInvitationResponse>(`/users/invitations/${id}/revoke`, {
      method: "POST",
    }),
};

export const orgApi = {
  current: () => apiFetch<OrganizationResponse>("/organizations/current"),
  update: (payload: Partial<{
    name: string;
    allowed_domains: string[];
    default_role_name: string;
  }>) =>
    apiFetch<OrganizationResponse>("/organizations/current", {
      method: "PATCH",
      body: payload,
    }),
};

// ---- Contracts -----------------------------------------------------------
export const contractsApi = {
  list: () => apiFetch<ContractResponse[]>("/contracts"),
  get: (id: string) => apiFetch<ContractResponse>(`/contracts/${id}`),
  types: () => apiFetch<ContractTypeOption[]>("/contracts/types"),
  typeNeeded: () => apiFetch<TypeNeededList>("/contracts/type-needed"),
  setType: (id: string, contract_type: string) =>
    apiFetch<ContractResponse>(`/contracts/${id}/type`, {
      method: "PUT",
      body: { contract_type },
    }),
  risk: (id: string) =>
    apiFetch<ContractRiskSummary>(`/contracts/${id}/risk`),
  computeRisk: (id: string) =>
    apiFetch<ContractRiskSummary>(`/contracts/${id}/risk`, { method: "POST" }),
  upload: (
    file: File,
    extra: { title?: string; counterparty_name?: string } = {},
  ) => {
    const form = new FormData();
    form.append("file", file);
    if (extra.title) form.append("title", extra.title);
    if (extra.counterparty_name)
      form.append("counterparty_name", extra.counterparty_name);
    return apiFetch<ContractUploadResponse>("/contracts/upload", {
      method: "POST",
      form,
    });
  },
  update: (id: string, payload: Record<string, unknown>) =>
    apiFetch<ContractResponse>(`/contracts/${id}`, {
      method: "PATCH",
      body: payload,
    }),
  lifecycleOptions: (id: string) =>
    apiFetch<LifecycleOptionsResponse>(`/contracts/${id}/lifecycle`),
  transition: (
    id: string,
    to_stage: ContractLifecycleStage,
    opts: { reason?: string; override?: boolean; signed_confirmation?: boolean } = {},
  ) =>
    apiFetch<ContractResponse>(`/contracts/${id}/lifecycle`, {
      method: "POST",
      body: { to_stage, ...opts },
    }),
  stageHistory: (id: string) =>
    apiFetch<ContractStageHistoryResponse[]>(`/contracts/${id}/stage-history`),
  reviewStatus: (id: string) =>
    apiFetch<ReviewStatusResponse>(`/contracts/${id}/review-status`),
  // Run the AI review again when it was interrupted (safe to press twice: the server returns the one in progress).
  retryReview: (id: string) =>
    apiFetch<ReviewRetryResponse>(`/contracts/${id}/review/retry`, { method: "POST", body: {} }),
  deviations: (id: string) =>
    apiFetch<ContractDeviation[]>(`/contracts/${id}/deviations`),
  reviewHistory: (id: string) =>
    apiFetch<ReviewHistoryVersion[]>(`/contracts/${id}/review-history`),
  plainSummary: (id: string) =>
    apiFetch<{ summary: string; generated: boolean }>(`/contracts/${id}/plain-summary`),
  logCounterpartyRevision: (id: string, file: File, change_summary?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (change_summary) form.append("change_summary", change_summary);
    return apiFetch<ContractVersionResponse>(`/contracts/${id}/counterparty-revision`, {
      method: "POST",
      form,
    });
  },
  clauses: (id: string) =>
    apiFetch<{ version_number: number | null; tree: boolean; clauses: ContractClause[] }>(`/contracts/${id}/clauses`),
  editorConfig: (id: string) =>
    apiFetch<{ enabled: boolean; server: string; config: Record<string, unknown>; version_number: number; original: boolean; read_only_reason?: string | null }>(
      `/contracts/${id}/editor/config`),
  revisionRound: (id: string) =>
    apiFetch<RevisionRound | null>(`/contracts/${id}/revisions/current`),
  decideRevisionChange: (id: string, roundId: string, changeId: string,
    decision: "open" | "accepted" | "kept" | "countered", counter_text?: string) =>
    apiFetch<RevisionRound>(`/contracts/${id}/revisions/${roundId}/changes/${changeId}`, {
      method: "POST", body: { decision, counter_text },
    }),
  finishRevisionRound: (id: string, roundId: string) =>
    apiFetch<RevisionRound>(`/contracts/${id}/revisions/${roundId}/finish`, { method: "POST" }),
  logNegotiationRevision: (
    id: string,
    file: File,
    party: "counterparty" | "internal" | "us",
    opts: { party_label?: string; change_summary?: string } = {},
  ) => {
    const form = new FormData();
    form.append("file", file);
    form.append("party", party);
    if (opts.party_label) form.append("party_label", opts.party_label);
    if (opts.change_summary) form.append("change_summary", opts.change_summary);
    return apiFetch<ContractVersionResponse>(`/contracts/${id}/negotiation-revision`, {
      method: "POST",
      form,
    });
  },
  notifyTeam: (id: string, team_id: string, message?: string) =>
    apiFetch<{ notified: number; team: string }>(`/contracts/${id}/notify-team`, {
      method: "POST",
      body: { team_id, ...(message ? { message } : {}) },
    }),
  parties: (id: string) => apiFetch<ContractParty[]>(`/contracts/${id}/parties`),
  counterpartyDirectory: (q?: string) =>
    apiFetch<CounterpartyOption[]>(`/contracts/counterparties${q ? `?q=${encodeURIComponent(q)}` : ""}`),
  addParty: (
    id: string,
    payload: { name: string; contact_email?: string; party_type?: string },
  ) => apiFetch<ContractParty>(`/contracts/${id}/parties`, { method: "POST", body: payload }),
  signers: (id: string) => apiFetch<SignerOption[]>(`/contracts/${id}/signers`),
  comments: (id: string) =>
    apiFetch<ContractComment[]>(`/contracts/${id}/comments`),
  addComment: (
    id: string,
    payload: {
      body: string;
      visibility?: "internal" | "shared";
      contract_version_id?: string;
      parent_comment_id?: string;
      mentioned_user_ids?: string[];
      anchor?: { start: number; end: number; quote: string } | null;
    },
  ) =>
    apiFetch<ContractComment>(`/contracts/${id}/comments`, {
      method: "POST",
      body: payload,
    }),
  resolveComment: (id: string, commentId: string, resolved: boolean) =>
    apiFetch<ContractComment>(`/contracts/${id}/comments/${commentId}/resolve`, {
      method: "POST",
      body: { resolved },
    }),
  deleteComment: (id: string, commentId: string) =>
    apiFetch<void>(`/contracts/${id}/comments/${commentId}`, { method: "DELETE" }),
  activity: (id: string, limit = 100) =>
    apiFetch<ContractActivityResponse[]>(
      `/contracts/${id}/activity${qs({ limit })}`,
    ),
  versions: (id: string) =>
    apiFetch<ContractVersionResponse[]>(`/contracts/${id}/versions`),
  versionText: (id: string, versionId: string) =>
    apiFetch<ContractTextSnapshotResponse>(
      `/contracts/${id}/versions/${versionId}/text`,
    ),
  // context: keep only that many unchanged lines around each change (the server collapses the rest into
  // one "gap" line). Left out, every line comes back.
  versionDiff: (id: string, baseVersionId: string, targetVersionId: string, context?: number) =>
    apiFetch<VersionDiffResponse>(
      `/contracts/${id}/versions/${baseVersionId}/diff/${targetVersionId}${qs({ context })}`,
    ),
  downloadVersion: (id: string, versionId: string, name?: string) =>
    apiDownload(`/contracts/${id}/versions/${versionId}/download`, name),
  proposeEdit: (
    id: string,
    payload: {
      original_text: string;
      replacement_text: string;
      rationale?: string;
      start_hint?: number;
    },
  ) =>
    apiFetch<ContractEditResponse>(`/contracts/${id}/edits/propose`, {
      method: "POST",
      body: payload,
    }),
  aiRedline: (id: string, instructions: string, playbookDeviationId?: string) =>
    apiFetch<{ edits: number; summary?: string | null }>(
      `/contracts/${id}/edits/ai-redline`,
      {
        method: "POST",
        body: { instructions, playbook_deviation_id: playbookDeviationId },
      },
    ),
  /** Start writing a suggested change for every open issue that has none, in the background. */
  draftIssueFixes: (id: string) =>
    apiFetch<DraftIssueFixesResponse>(`/contracts/${id}/edits/draft-issue-fixes`, {
      method: "POST",
    }),
  /** The latest such job (the one a review started, or one asked for by hand), or null. */
  issueFixJob: (id: string) =>
    apiFetch<IssueFixJob | null>(`/contracts/${id}/edits/draft-issue-fixes`),
  exportDocx: (id: string, name?: string) =>
    apiDownload(`/contracts/${id}/export-docx`, name),
  updateText: (
    id: string,
    payload: { text: string; change_summary?: string },
  ) =>
    apiFetch<ContractVersionResponse>(`/contracts/${id}/text`, {
      method: "PUT",
      body: payload,
    }),
  restoreVersion: (id: string, versionId: string) =>
    apiFetch<ContractVersionResponse>(
      `/contracts/${id}/versions/${versionId}/restore`,
      { method: "POST" },
    ),
  edits: (id: string, status_filter?: string) =>
    apiFetch<ContractEditResponse[]>(
      `/contracts/${id}/edits${qs({ status_filter })}`,
    ),
  acceptEdit: (id: string, editId: string, comment?: string) =>
    apiFetch<ContractEditResponse>(`/contracts/${id}/edits/${editId}/accept`, {
      method: "POST",
      body: { comment },
    }),
  rejectEdit: (id: string, editId: string, comment?: string) =>
    apiFetch<ContractEditResponse>(`/contracts/${id}/edits/${editId}/reject`, {
      method: "POST",
      body: { comment },
    }),
  shares: (id: string) =>
    apiFetch<ContractShareResponse[]>(`/contracts/${id}/shares`),
  createShare: (
    id: string,
    payload: {
      contract_version_id?: string;
      access_mode?: string;
      expires_at?: string;
      passcode?: string;
      download_allowed?: boolean;
    },
  ) =>
    apiFetch<ContractShareCreateResponse>(`/contracts/${id}/shares`, {
      method: "POST",
      body: payload,
    }),
};

// ---- Assistant -----------------------------------------------------------
export const assistantApi = {
  sessions: (params: Record<string, unknown> = {}) =>
    apiFetch<AssistantSession[]>(`/assistant/sessions${qs(params)}`),
  createSession: (payload: {
    session_type?: string;
    title?: string;
    contract_id?: string;
    tabular_review_id?: string;
  }) =>
    apiFetch<AssistantSession>("/assistant/sessions", {
      method: "POST",
      body: payload,
    }),
  session: (id: string) =>
    apiFetch<{
      session: AssistantSession;
      contract_handles: unknown[];
      /** A still-actionable confirmation, so a reloaded chat can show its card. */
      pending_confirmation: {
        confirmation_id: string;
        assistant_run_id: string;
        tool_name: string;
        details: Record<string, string>;
        expires_at: string | null;
      } | null;
      /** The chat's most recent answer, so a reopened chat can watch it or explain it. */
      latest_run: AssistantRunSummary | null;
    }>(`/assistant/sessions/${id}`),
  updateSession: (id: string, payload: { title?: string; status?: string }) =>
    apiFetch<AssistantSession>(`/assistant/sessions/${id}`, {
      method: "PATCH",
      body: payload,
    }),
  messages: (id: string, limit = 100) =>
    apiFetch<AssistantMessage[]>(
      `/assistant/sessions/${id}/messages${qs({ limit })}`,
    ),
  /** Stop button: the answer stops at its next check and keeps what it has. */
  cancelRun: (runId: string) =>
    apiFetch<{ assistant_run_id: string; run_status: string; cancel_requested: boolean }>(
      `/assistant/runs/${runId}/cancel`,
      { method: "POST" },
    ),
  confirm: (confirmationId: string) =>
    apiFetch<{
      confirmation_id: string;
      status: string;
      assistant_run_id: string;
      resume_required: boolean;
    }>(`/assistant/confirmations/${confirmationId}/confirm`, { method: "POST" }),
  reject: (confirmationId: string, reason?: string) =>
    apiFetch<{
      confirmation_id: string;
      status: string;
      assistant_run_id: string;
      resume_required: boolean;
    }>(`/assistant/confirmations/${confirmationId}/reject`, {
      method: "POST",
      body: { reason },
    }),
};

// ---- Workflows -----------------------------------------------------------
export const promptsApi = {
  list: () => apiFetch<Prompt[]>("/prompt-library"),
  create: (payload: {
    name: string;
    workflow_type?: string;
    visibility?: string;
    description?: string;
    definition?: Record<string, unknown>;
  }) => apiFetch<Prompt>("/prompt-library", { method: "POST", body: payload }),
  update: (
    id: string,
    payload: {
      name?: string;
      description?: string | null;
      definition?: Record<string, unknown>;
      visibility?: string;
      shared_user_ids?: string[];
      note?: string;
    },
  ) => apiFetch<Prompt>(`/prompt-library/${id}`, { method: "PATCH", body: payload }),
  versions: (id: string) =>
    apiFetch<PromptVersion[]>(`/prompt-library/${id}/versions`),
  revert: (id: string, versionId: string) =>
    apiFetch<Prompt>(`/prompt-library/${id}/versions/${versionId}/revert`, {
      method: "POST",
    }),
  launch: (id: string, payload: { mode?: string; contract_id?: string } = {}) =>
    apiFetch<void>(`/prompt-library/${id}/launch`, { method: "POST", body: payload }),
  analytics: () =>
    apiFetch<Record<string, PromptUsage>>("/prompt-library/analytics"),
};

// ---- Flows (workflow engine) ---------------------------------------------
type FlowBody = {
  name?: string;
  description?: string | null;
  enabled?: boolean;
  eval_order?: number;
  criteria?: Workflow["criteria"];
  steps?: Array<{
    id?: string;
    type: string;
    name: string;
    config?: Record<string, unknown>;
    parallel?: boolean;
    cond?: { field: string; op: string; value: string } | null;
  }>;
};

export const workflowsApi = {
  listFlows: () => apiFetch<Workflow[]>("/workflows"),
  getFlow: (id: string) => apiFetch<Workflow>(`/workflows/${id}`),
  seedFlows: () =>
    apiFetch<{ added: number; flows: Workflow[] }>("/workflows/seed", { method: "POST", body: {} }),
  createFlow: (body: FlowBody) =>
    apiFetch<Workflow>("/workflows", { method: "POST", body }),
  updateFlow: (id: string, body: FlowBody) =>
    apiFetch<Workflow>(`/workflows/${id}`, { method: "PATCH", body }),
  startFlow: (request_id: string, flow_id?: string) =>
    apiFetch<WorkflowRun>("/workflows/start", {
      method: "POST",
      body: flow_id ? { request_id, flow_id } : { request_id },
    }),
  runForRequest: (request_id: string) =>
    apiFetch<WorkflowRun | null>(`/workflows/runs/by-request/${request_id}`),
  runForContract: (contract_id: string) =>
    apiFetch<WorkflowRun | null>(`/workflows/runs/by-contract/${contract_id}`),
  startForContract: (contract_id: string, flow_id?: string) =>
    apiFetch<WorkflowRun>("/workflows/start-for-contract", {
      method: "POST",
      body: flow_id ? { contract_id, flow_id } : { contract_id },
    }),
  lifecycle: (q: { request_id?: string; contract_id?: string }) =>
    apiFetch<Partial<Record<LifecycleStage, LifecycleRow[]>>>(
      `/workflows/lifecycle?${new URLSearchParams(q as Record<string, string>)}`),
  completeStep: (run_id: string, note?: string, step_idx?: number, override_reason?: string, rework_reply?: string) =>
    apiFetch<WorkflowRun>(`/workflows/runs/${run_id}/complete-step`, {
      method: "POST",
      body: {
        ...(note ? { note } : {}),
        ...(step_idx != null ? { step_idx } : {}),
        // Only sent to send a contract on with suggestions still open; the server checks the permission.
        ...(override_reason ? { override_reason } : {}),
        // The answer to a rejected approval; the server asks for it only while one is owed.
        ...(rework_reply ? { rework_reply } : {}),
      },
    }),
  refreshRun: (run_id: string) =>
    apiFetch<WorkflowRun>(`/workflows/runs/${run_id}/refresh`, { method: "POST", body: {} }),
  // A review step that stopped because its AI review was interrupted: run the review again and set the step going.
  retryReview: (run_id: string) =>
    apiFetch<WorkflowRun>(`/workflows/runs/${run_id}/retry-review`, { method: "POST", body: {} }),
  counterparty: (run_id: string) =>
    apiFetch<CounterpartyState>(`/workflows/runs/${run_id}/counterparty`),
  sendToCounterparty: (
    run_id: string,
    payload: { recipient_email: string; recipient_name?: string; message?: string },
  ) =>
    apiFetch<CounterpartyState>(`/workflows/runs/${run_id}/counterparty/send`, {
      method: "POST",
      body: payload,
    }),
  returnStep: (run_id: string, to_idx?: number, note?: string) =>
    apiFetch<WorkflowRun>(`/workflows/runs/${run_id}/return`, { method: "POST", body: { ...(to_idx != null ? { to_idx } : {}), ...(note ? { note } : {}) } }),
  comment: (run_id: string, text: string, idx?: number) =>
    apiFetch<WorkflowRun>(`/workflows/runs/${run_id}/comment`, { method: "POST", body: { text, ...(idx != null ? { idx } : {}) } }),
};

// ---- Playbooks -----------------------------------------------------------
// ---- Drafting templates (our standard paper, one per playbook) -------------
export const draftingTemplatesApi = {
  // `=== true`: react-query hands a bare `queryFn: draftingTemplatesApi.list` its context object.
  list: (includeRetired = false) =>
    apiFetch<DraftingTemplateSummary[]>(`/drafting-templates${includeRetired === true ? "?include_retired=true" : ""}`),
  get: (key: string) => apiFetch<DraftingTemplate>(`/drafting-templates/${key}`),
  versions: (key: string) => apiFetch<DraftingTemplateVersion[]>(`/drafting-templates/${key}/versions`),
  preview: (key: string, body: string) =>
    apiFetch<{ text: string }>(`/drafting-templates/${key}/preview`, { method: "POST", body: { body } }),
  save: (key: string, payload: TemplateSavePayload) =>
    apiFetch<TemplateMutationResult>(`/drafting-templates/${key}`, { method: "PUT", body: payload }),
  reset: (key: string, payload: TemplateVersionAction) =>
    apiFetch<TemplateMutationResult>(`/drafting-templates/${key}/reset`, { method: "POST", body: payload }),
  restore: (key: string, version: number, payload: TemplateVersionAction) =>
    apiFetch<TemplateMutationResult>(`/drafting-templates/${key}/versions/${version}/restore`, { method: "POST", body: payload }),
  // Queues one paid AI review and returns the recorded check (202). `body` = the editor's unsaved text; left out = the saved wording.
  check: (key: string, body?: string) =>
    apiFetch<TemplateCheck>(`/drafting-templates/${key}/checks`, { method: "POST", body: body === undefined ? {} : { body } }),
  checks: (key: string) => apiFetch<TemplateCheck[]>(`/drafting-templates/${key}/checks`),
  checkDetail: (key: string, checkId: string) => apiFetch<TemplateCheck>(`/drafting-templates/${key}/checks/${checkId}`),
  checkAll: () => apiFetch<CheckAllResult>("/drafting-templates/check-all", { method: "POST", body: {} }),
  setPlaybook: (key: string, payload: TemplatePlaybookChange) =>
    apiFetch<TemplateMutationResult>(`/drafting-templates/${key}/playbook`, { method: "PUT", body: payload }),
  adoptStandardPlaybook: (key: string, payload: TemplateStandardAdopt) =>
    apiFetch<TemplateMutationResult>(`/drafting-templates/${key}/playbook/standard`, { method: "POST", body: payload }),
  options: () => apiFetch<TemplateTypeOptions>("/drafting-templates/options"),
};

export const playbooksApi = {
  list: () => apiFetch<PlaybookResponse[]>("/playbooks"),
  create: (name: string, description?: string) =>
    apiFetch<PlaybookResponse>("/playbooks", {
      method: "POST",
      body: { name, description },
    }),
  generateFromDocument: (form: FormData) =>
    apiFetch<PlaybookResponse>("/playbooks/generate-from-document", { form }),
  buildExtract: (form: FormData) =>
    apiFetch<ExtractedDoc[]>("/playbooks/build/extract", { form }),
  buildChat: (payload: {
    message: string;
    conversation: { role: string; content: string }[];
    current_rules: PlaybookDraftRule[];
    documents: { filename: string; content: string }[];
    name?: string;
  }) =>
    apiFetch<BuildChatResponse>("/playbooks/build/chat", { method: "POST", body: payload }),
  buildSave: (payload: { name: string; description?: string; rules: PlaybookDraftRule[] }) =>
    apiFetch<PlaybookResponse>("/playbooks/build/save", { method: "POST", body: payload }),
  insights: (id: string) =>
    apiFetch<PlaybookInsights>(`/playbooks/${id}/insights`, { method: "POST" }),
  applyInsight: (
    id: string,
    payload: {
      clause_type: string;
      preferred_position?: string | null;
      fallback_position?: string | null;
      negotiation_guidance?: string | null;
      summary?: string;
    },
  ) =>
    apiFetch<PlaybookVersionResponse>(`/playbooks/${id}/insights/apply`, {
      method: "POST",
      body: payload,
    }),
  get: (id: string) => apiFetch<PlaybookResponse>(`/playbooks/${id}`),
  versions: (id: string) =>
    apiFetch<PlaybookVersionResponse[]>(`/playbooks/${id}/versions`),
  createVersion: (id: string, source_version_id?: string, summary?: string) =>
    apiFetch<PlaybookVersionResponse>(`/playbooks/${id}/versions`, {
      method: "POST",
      body: { source_version_id, summary },
    }),
  expand: (id: string) =>
    apiFetch<PlaybookVersionResponse>(`/playbooks/${id}/expand`, {
      method: "POST",
    }),
  publish: (id: string, version_id?: string) =>
    apiFetch<PlaybookResponse>(`/playbooks/${id}/publish`, {
      method: "POST",
      body: { version_id },
    }),
  rules: (id: string, versionId: string) =>
    apiFetch<PlaybookRuleResponse[]>(
      `/playbooks/${id}/versions/${versionId}/rules`,
    ),
  createRule: (id: string, versionId: string, payload: Record<string, unknown>) =>
    apiFetch<PlaybookRuleResponse>(
      `/playbooks/${id}/versions/${versionId}/rules`,
      { method: "POST", body: payload },
    ),
  updateRule: (
    id: string,
    versionId: string,
    ruleId: string,
    payload: Record<string, unknown>,
  ) =>
    apiFetch<PlaybookRuleResponse>(
      `/playbooks/${id}/versions/${versionId}/rules/${ruleId}`,
      { method: "PATCH", body: payload },
    ),
  deleteRule: (id: string, versionId: string, ruleId: string) =>
    apiFetch<void>(`/playbooks/${id}/versions/${versionId}/rules/${ruleId}`, {
      method: "DELETE",
    }),
  runs: (id: string) =>
    apiFetch<PlaybookRunResponse[]>(`/playbooks/${id}/runs`),
  createRun: (
    id: string,
    payload: {
      contract_id: string;
      playbook_version_id?: string;
      create_redline?: boolean;
      test_mode?: boolean;
      use_ai?: boolean;
    },
  ) =>
    apiFetch<PlaybookRunResponse>(`/playbooks/${id}/runs`, {
      method: "POST",
      body: payload,
    }),
  runDetail: (runId: string) =>
    apiFetch<PlaybookRunDetailResponse>(`/playbooks/runs/${runId}`),
  decideDeviation: (
    deviationId: string,
    decision: string,
    rationale?: string,
  ) =>
    apiFetch(`/playbooks/deviations/${deviationId}/decisions`, {
      method: "POST",
      body: { decision, rationale },
    }),
};

// ---- Approvals -----------------------------------------------------------
export const approvalsApi = {
  chain: (contractId: string) =>
    apiFetch<{ steps: ApprovalChainStep[] }>(
      `/approvals/contracts/${contractId}/chain`,
    ),
  list: () => apiFetch<ApprovalRequest[]>("/approvals"),
  decide: (
    id: string,
    decision: "approve" | "reject",
    comment?: string,
    acknowledgedOpenRisks?: boolean,
  ) =>
    apiFetch<ApprovalRequest>(`/approvals/requests/${id}/decision`, {
      method: "POST",
      body: { decision, comment, acknowledged_open_risks: acknowledgedOpenRisks ?? false },
    }),
  reassign: (id: string, to_user_id: string, kind: "delegate" | "escalate") =>
    apiFetch<ApprovalRequest>(`/approvals/requests/${id}/reassign`, {
      method: "POST",
      body: { to_user_id, kind },
    }),
  reviewByToken: (token: string) =>
    apiFetch<ApprovalReviewContext>(`/approvals/review/${token}`, { noRetry: true }),
  tokenDecide: (token: string, decision: "approve" | "reject", comment?: string) =>
    apiFetch<{ approval_request_id: string; status: string; contract_id: string }>(
      "/approvals/token-decision",
      { method: "POST", body: { token, decision, comment }, noRetry: true },
    ),

  eligibleApprovers: () => apiFetch<ApproverBrief[]>("/approvals/eligible-approvers"),
  /** Only the people this approval can be handed to (the server refuses anyone else). */
  reassignCandidates: (id: string, kind: "delegate" | "escalate") =>
    apiFetch<ApproverBrief[]>(`/approvals/requests/${id}/reassign-candidates?kind=${kind}`),
};

// ---- Signatures ----------------------------------------------------------
export const signaturesApi = {
  list: () => apiFetch<SignatureRequest[]>("/signatures"),
  send: (payload: {
    contract_id: string;
    contract_version_id?: string;
    recipients: SignatureRecipient[];
    override_lifecycle?: boolean;
  }) =>
    apiFetch<SignatureRequest>("/signatures/requests", {
      method: "POST",
      body: payload,
    }),
  sync: (id: string, completed = true, declined = false) =>
    apiFetch<SignatureRequest>(`/signatures/requests/${id}/sync`, {
      method: "POST",
      body: { completed, declined },
    }),
};

// ---- Obligations ---------------------------------------------------------
export const noticesApi = {
  list: (params: NoticeListParams = {}) => apiFetch<NoticeListResponse>(`/notices${qs(params as Record<string, unknown>)}`),
  summary: () => apiFetch<NoticeSummary>("/notices/summary"),
  cases: (params: CaseListParams = {}) => apiFetch<CaseListResponse>(`/notices/cases${qs(params as Record<string, unknown>)}`),
  week: (p: WeekParams = {}) => apiFetch<NoticeWeek>(`/notices/week${qs(p as Record<string, unknown>)}`),
  fix: () => apiFetch<FixList>("/notices/fix"),
  portfolio: (period: NoticePeriod = "90d") => apiFetch<Portfolio>(`/notices/portfolio${qs({ period })}`),
  quarterlyReport: (quarter: string) => apiFetch<QuarterlyReport>(`/notices/reports/quarterly${qs({ quarter })}`),
  downloadQuarterlyXlsx: (quarter: string) =>
    apiDownload(`/notices/reports/quarterly${qs({ quarter, format: "xlsx" })}`, `notices-${quarter}.xlsx`),
  department: () => apiFetch<NoticeDepartmentView>("/notices/department"),
  deptViewers: () => apiFetch<DeptViewer[]>("/notices/admin/department-viewers"),
  addDeptViewer: (b: DeptViewerCreate) => apiFetch<DeptViewer>("/notices/admin/department-viewers", { method: "POST", body: b }),
  removeDeptViewer: (id: ID) => apiFetch<void>(`/notices/admin/department-viewers/${id}`, { method: "DELETE" }),
  departments: () => apiFetch<string[]>("/notices/departments"),
  hearings: (id: ID) => apiFetch<HearingList>(`/notices/${id}/hearings`),
  addHearing: (id: ID, b: HearingCreate) => apiFetch<HearingList>(`/notices/${id}/hearings`, { method: "POST", body: b }),
  recordOutcome: (id: ID, hid: ID, b: OutcomeRequest) =>
    apiFetch<HearingList>(`/notices/${id}/hearings/${hid}/outcome`, { method: "POST", body: b }),
  reviewUpdates: (id: ID, b: ReviewUpdatesRequest) =>
    apiFetch<NoticeDetail>(`/notices/${id}/court-updates/review`, { method: "POST", body: b }),
  bulk: (b: BulkRequest) => apiFetch<BulkResult>("/notices/bulk", { method: "POST", body: b }),
  workflows: (params: WorkflowListParams = {}) => apiFetch<WorkflowListResponse>(`/notices/workflows${qs(params as Record<string, unknown>)}`),
  setDocumentDate: (id: ID, docId: ID, payload: DocumentPatch) =>
    apiFetch<NoticeDetail>(`/notices/${id}/documents/${docId}`, { method: "PATCH", body: payload }),
  searchNames: {
    list: () => apiFetch<SearchNamesEntity[]>("/notices/search-names"),
    resolve: (name: string) =>
      apiFetch<{ entity: SearchNamesEntity | null; normalized: string }>("/notices/search-names/resolve", { method: "POST", body: { name } }),
    createEntity: (name: string) =>
      apiFetch<SearchNamesEntity>("/notices/search-names/entities", { method: "POST", body: { name } }),
    suggest: (entityId: string) =>
      apiFetch<AliasSuggestions>(`/notices/search-names/${entityId}/suggest`, { method: "POST" }),
    save: (entityId: string, aliases: string[]) =>
      apiFetch<SearchNamesSaved>(`/notices/search-names/${entityId}`, { method: "PUT", body: { aliases } }),
  },
  entities: () => apiFetch<NoticeEntitiesOverview>("/notices/entities"),
  searchEntity: (entityId: ID) => apiFetch<DiscoveryStart>(`/notices/entities/${entityId}/search`, { method: "POST" }),
  legalRequests: (id: ID) => apiFetch<NoticeLegalRequests>(`/notices/${id}/legal-requests`),
  askLegal: (id: ID, payload: LegalRequestCreate) =>
    apiFetch<NoticeLegalRequest>(`/notices/${id}/legal-requests`, { method: "POST", body: payload }),
  completeStep: (id: ID, stepId: string, payload: StepCompleteRequest) =>
    apiFetch<NoticeDetail>(`/notices/${id}/steps/${stepId}/complete`, { method: "POST", body: payload }),
  settlementOffer: (id: ID, b: SettlementOfferRequest) =>
    apiFetch<NoticeDetail>(`/notices/${id}/settlement-offer`, { method: "POST", body: b }),
  assignees: () => apiFetch<NoticeAssignees>("/notices/assignees"),
  categories: () => apiFetch<NoticeCategory[]>("/notices/categories"),
  upload: (file: File, fields: { received_via: NoticeReceivedVia; received_on: ISODate; served_on?: ISODate }) => {
    const form = new FormData();
    form.append("file", file);
    form.append("received_via", fields.received_via);
    form.append("received_on", fields.received_on);
    if (fields.served_on) form.append("served_on", fields.served_on);
    return apiFetch<NoticeDetail>("/notices/upload", { method: "POST", form });
  },
  createOutgoing: (payload: NoticeOutgoingCreate) =>
    apiFetch<NoticeDetail>("/notices/outgoing", { method: "POST", body: payload }),
  previewDeadline: (payload: DeadlinePreviewRequest) =>
    apiFetch<DeadlinePreview>("/notices/deadline-preview", { method: "POST", body: payload }),
  get: (id: ID) => apiFetch<NoticeDetail>(`/notices/${id}`),
  update: (id: ID, payload: NoticePatch) =>
    apiFetch<NoticeDetail>(`/notices/${id}`, { method: "PATCH", body: payload }),
  remove: (id: ID) => apiFetch<void>(`/notices/${id}`, { method: "DELETE" }),
  attach: (id: ID, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<NoticeDetail>(`/notices/${id}/documents`, { method: "POST", form });
  },
  documentBlob: (id: ID, docId: ID) => apiBlob(`/notices/${id}/documents/${docId}/content`),
  downloadDocument: (id: ID, docId: ID, name: string) =>
    apiDownload(`/notices/${id}/documents/${docId}/content?download=true`, name),
  review: (id: ID, payload: NoticeReviewSubmit) =>
    apiFetch<NoticeDetail>(`/notices/${id}/review`, { method: "POST", body: payload }),
  legalHold: (id: ID, on: boolean) =>
    apiFetch<NoticeDetail>(`/notices/${id}/legal-hold`, { method: "POST", body: { on } }),
  readAgain: (id: ID) => apiFetch<NoticeDetail>(`/notices/${id}/read-again`, { method: "POST" }),
  acknowledge: (id: ID) => apiFetch<NoticeDetail>(`/notices/${id}/acknowledge`, { method: "POST" }),
  reassign: (id: ID, payload: ReassignRequest) =>
    apiFetch<NoticeDetail>(`/notices/${id}/reassign`, { method: "POST", body: payload }),
  draftReply: (id: ID) => apiFetch<NoticeDetail>(`/notices/${id}/draft-reply`, { method: "POST" }),
  recordResponse: (id: ID, payload: ResponseRecord) =>
    apiFetch<NoticeDetail>(`/notices/${id}/response`, { method: "POST", body: payload }),
  escalate: (id: ID, payload: { reason: string }) =>
    apiFetch<NoticeDetail>(`/notices/${id}/escalate`, { method: "POST", body: payload }),
  notOurs: (id: ID, payload: { reason: string }) =>
    apiFetch<NoticeDetail>(`/notices/${id}/not-ours`, { method: "POST", body: payload }),
  moveToIntake: (id: ID, payload: { note?: string }) =>
    apiFetch<NoticeDetail>(`/notices/${id}/move-to-intake`, { method: "POST", body: payload }),
  close: (id: ID, payload: { note?: string }) =>
    apiFetch<NoticeDetail>(`/notices/${id}/close`, { method: "POST", body: payload }),
  markSent: (id: ID, payload: { sent_on: ISODate }) =>
    apiFetch<NoticeDetail>(`/notices/${id}/mark-sent`, { method: "POST", body: payload }),
  clearDuplicate: (id: ID) => apiFetch<NoticeDetail>(`/notices/${id}/duplicate/clear`, { method: "POST" }),
  setLegalHold: (id: ID, payload: { on: boolean }) =>
    apiFetch<NoticeDetail>(`/notices/${id}/legal-hold`, { method: "POST", body: payload }),
  addDeadline: (id: ID, payload: { due_date: ISODate; title: string }) =>
    apiFetch<NoticeDetail>(`/notices/${id}/deadlines`, { method: "POST", body: payload }),
  confirmDeadline: (id: ID, deadlineId: ID) =>
    apiFetch<NoticeDetail>(`/notices/${id}/deadlines/${deadlineId}/confirm`, { method: "POST" }),
  replaceDeadline: (id: ID, deadlineId: ID, payload: { due_date: ISODate; note: string }) =>
    apiFetch<NoticeDetail>(`/notices/${id}/deadlines/${deadlineId}/replace`, { method: "POST", body: payload }),
  cancelDeadline: (id: ID, deadlineId: ID, payload: { reason: string }) =>
    apiFetch<NoticeDetail>(`/notices/${id}/deadlines/${deadlineId}/cancel`, { method: "POST", body: payload }),
};

export const courtApi = {
  panel: (noticeId: ID) => apiFetch<CourtPanel>(`/notices/${noticeId}/court`),
  history: (noticeId: ID, page = 1) =>
    apiFetch<CourtHistory>(`/notices/${noticeId}/court/history${qs({ page })}`),
  run: (noticeId: ID, runId: ID) => apiFetch<CourtRun>(`/notices/${noticeId}/court/runs/${runId}`),
  refresh: (noticeId: ID) =>
    apiFetch<CourtRefreshResponse>(`/notices/${noticeId}/court/refresh`, { method: "POST" }),
  search: (noticeId: ID, payload: CourtSearchRequest) =>
    apiFetch<CourtCandidate[]>(`/notices/${noticeId}/court/search`, { method: "POST", body: payload }),
  link: (noticeId: ID, candidateId: ID) =>
    apiFetch<CourtPanel>(`/notices/${noticeId}/court/link`, { method: "POST", body: { candidate_id: candidateId } }),
  unlink: (noticeId: ID, note?: string) =>
    apiFetch<CourtPanel>(`/notices/${noticeId}/court/unlink`, { method: "POST", body: { note } }),
  leaveUnlinked: (noticeId: ID, note?: string) =>
    apiFetch<CourtPanel>(`/notices/${noticeId}/court/leave-unlinked`, { method: "POST", body: { note } }),
  enterFacts: (noticeId: ID, payload: CourtFactsRequest) =>
    apiFetch<CourtPanel>(`/notices/${noticeId}/court/facts`, { method: "POST", body: payload }),
  /** Downloads the order from the court record once (paid, can take minutes), stores it and starts AI reading. */
  fetchOrderDocument: (noticeId: ID, orderId: ID) =>
    apiFetch<CourtOrder>(`/notices/${noticeId}/court/orders/${orderId}/document`, { method: "POST" }),
  orderBlob: (noticeId: ID, orderId: ID) => apiBlob(`/notices/${noticeId}/court/orders/${orderId}/document/content`),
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
};

export const noticeAdminApi = {
  createCategory: (p: NoticeCategoryCreate) =>
    apiFetch<NoticeCategory>("/notices/categories", { method: "POST", body: p }),
  updateCategory: (id: ID, p: NoticeCategoryPatch) =>
    apiFetch<NoticeCategory>(`/notices/categories/${id}`, { method: "PATCH", body: p }),
  reorderCategories: (ids: ID[]) =>
    apiFetch<NoticeCategory[]>("/notices/categories/reorder", { method: "POST", body: { ids } }),
  rules: () => apiFetch<NoticeRoutingRule[]>("/notices/routing-rules"),
  createRule: (p: NoticeRoutingRuleCreate) =>
    apiFetch<NoticeRoutingRule>("/notices/routing-rules", { method: "POST", body: p }),
  updateRule: (id: ID, p: NoticeRoutingRulePatch) =>
    apiFetch<NoticeRoutingRule>(`/notices/routing-rules/${id}`, { method: "PATCH", body: p }),
  reorderRules: (ids: ID[]) =>
    apiFetch<NoticeRoutingRule[]>("/notices/routing-rules/reorder", { method: "POST", body: { ids } }),
  courtOverview: () => apiFetch<CourtAdminOverview>("/notices/court/admin"),
  updateCourtSettings: (p: CourtSettingsPatch) =>
    apiFetch<CourtAdminOverview>("/notices/court/settings", { method: "PATCH", body: p }),
  providerCheck: () => apiFetch<CourtProviderStatus>("/notices/court/provider-check", { method: "POST" }),
  refreshStale: () => apiFetch<CourtRefreshStaleResult>("/notices/court/refresh-stale", { method: "POST" }),
};

export const obligationsApi = {
  list: (params: { contract_id?: string; status_filter?: string; date_state?: string; limit?: number } = {}) =>
    apiFetch<Obligation[]>(`/obligations${qs(params)}`),
  summary: () => apiFetch<ObligationSummary>("/obligations/summary"),
  update: (id: string, payload: Record<string, unknown>) =>
    apiFetch<Obligation>(`/obligations/${id}`, {
      method: "PATCH",
      body: payload,
    }),
  complete: (id: string) =>
    apiFetch<Obligation>(`/obligations/${id}/complete`, { method: "POST" }),
  extract: (contract_id: string) =>
    apiFetch<{ job_id: string; status: string; started?: boolean }>(
      `/obligations/extract${qs({ contract_id })}`,
      { method: "POST" },
    ),
  runReminders: () =>
    apiFetch<{
      reminders_sent: number;
      reminders_failed: number;
      /** Left unsent: nobody active who can open the contract to send it to. */
      reminders_skipped: number;
      marked_overdue: number;
      marked_due_soon: number;
    }>("/obligations/run-reminders", { method: "POST" }),
};

// ---- Renewals ------------------------------------------------------------
export const renewalsApi = {
  list: (contract_id?: string) =>
    apiFetch<RenewalEvent[]>(`/renewals${qs({ contract_id })}`),
  decide: (
    id: string,
    decision: "renew" | "terminate" | "renegotiate",
    note?: string,
  ) =>
    apiFetch<RenewalEvent>(`/renewals/${id}/decision`, {
      method: "POST",
      body: { decision, note },
    }),
  runWindowCheck: () =>
    apiFetch<{ contracts_moved_to_renewal_due: number }>(
      "/renewals/run-window-check",
      { method: "POST" },
    ),
  recommendation: (id: string) =>
    apiFetch<RenewalRecommendation>(`/renewals/${id}/recommendation`),
  /** Empty body confirms the dates shown (the re-count, if it needs
   *  re-confirming); a typed date replaces the calculated one; `no_end_date`
   *  settles "the form's end date is wrong, it runs until terminated". */
  confirmDates: (
    id: string,
    payload: { expiration_date?: string; notice_date?: string; no_end_date?: boolean } = {},
  ) =>
    apiFetch<RenewalEvent>(`/renewals/${id}/confirm-dates`, { method: "POST", body: payload }),
};

// ---- Trademarks -----------------------------------------------------------
export const trademarksApi = {
  list: () => apiFetch<Trademark[]>("/trademarks"),
  get: (id: string) => apiFetch<Trademark>(`/trademarks/${id}`),
  create: (payload: TrademarkCreatePayload) =>
    apiFetch<Trademark>("/trademarks", { method: "POST", body: payload }),
  update: (id: string, payload: TrademarkUpdatePayload) =>
    apiFetch<Trademark>(`/trademarks/${id}`, { method: "PATCH", body: payload }),
  intake: (payload: IntakeSubmitPayload) =>
    apiFetch<Trademark>("/trademarks/intake", { method: "POST", body: payload }),
  dashboard: () => apiFetch<TrademarkDashboardMetrics>("/trademarks/dashboard"),
  calendar: () => apiFetch<PortfolioRenewalsResponse>("/trademarks/calendar"),
  searchSimilar: (payload: SearchSimilarRequest) =>
    apiFetch<SearchSimilarResponse>("/trademarks/search-similar", {
      method: "POST",
      body: payload,
    }),
  revealWebResults: (queryId: string, indexes: number[] | null) =>
    apiFetch<RevealWebResultsResponse>(
      `/trademarks/search-similar/${queryId}/reveal`,
      { method: "POST", body: { indexes } },
    ),
  uploadDocument: (form: FormData) =>
    apiFetch<UploadDocumentResponse>("/trademarks/documents/upload", { form }),
  extractFields: (payload: ExtractRequest) =>
    apiFetch<ExtractResponse>("/trademarks/documents/extract", {
      method: "POST",
      body: payload,
    }),
  ingest: (payload: IngestRequest) =>
    apiFetch<IngestResponse>("/trademarks/documents/ingest", {
      method: "POST",
      body: payload,
    }),
  searchRuns: (id: string) => apiFetch<TrademarkSearchRun[]>(`/trademarks/${id}/search-runs`),
  searchRun: (runId: string) => apiFetch<TrademarkSearchRunDetail>(`/trademarks/search-runs/${runId}`),
  updateSearchRun: (runId: string, payload: SearchRunUpdatePayload) =>
    apiFetch<TrademarkSearchRunDetail>(`/trademarks/search-runs/${runId}`, { method: "PATCH", body: payload }),
  exportSearchRun: (runId: string) =>
    apiDownload(`/trademarks/search-runs/${runId}/export`, "trademark-search.xlsx"),
  recordDecision: (id: string, payload: TrademarkDecisionPayload) =>
    apiFetch<Trademark>(`/trademarks/${id}/decision`, { method: "POST", body: payload }),
  recordFiling: (id: string, payload: TrademarkFilingPayload) =>
    apiFetch<Trademark>(`/trademarks/${id}/filing`, { method: "POST", body: payload }),
  postFilingUpdate: (id: string, payload: TrademarkPostFilingPayload) =>
    apiFetch<Trademark>(`/trademarks/${id}/post-filing-update`, { method: "POST", body: payload }),
  openResponse: (id: string, payload: TrademarkResponsePayload) =>
    apiFetch<Trademark>(`/trademarks/${id}/responses`, { method: "POST", body: payload }),
  activity: (id: string) => apiFetch<TrademarkActivityEntry[]>(`/trademarks/${id}/activity`),
  byRequest: (requestId: string) => apiFetch<TrademarkByRequest>(`/trademarks/by-request/${requestId}`),
  integrationsStatus: () =>
    apiFetch<IntegrationStatusResponse>("/trademarks/integrations/status"),
  testIntegration: (service: string) =>
    apiFetch<IntegrationTestResponse>(`/trademarks/integrations/test/${service}`, {
      method: "POST",
    }),
  classifyGoods: (payload: ClassSuggestionRequest) =>
    apiFetch<ClassSuggestionResponse>("/trademarks/classify-goods", {
      method: "POST",
      body: payload,
    }),
  explainConflict: (payload: ExplainConflictRequest) =>
    apiFetch<ExplainConflictResponse>("/trademarks/explain-conflict", {
      method: "POST",
      body: payload,
    }),
  digest: () => apiFetch<PortfolioDigestResponse>("/trademarks/reports/digest"),
  regenerateDigest: () =>
    apiFetch<PortfolioDigestResponse>("/trademarks/reports/digest/regenerate", { method: "POST" }),
  portfolioStats: () => apiFetch<PortfolioStatsResponse>("/trademarks/reports/stats"),
  atRisk: () => apiFetch<TrademarkSummary[]>("/trademarks/reports/at-risk"),
  continueFromIntake: (intakeRequestId: string, payload: TrademarkFromIntakeRequest) =>
    apiFetch<Trademark>(`/trademarks/from-intake/${intakeRequestId}`, {
      method: "POST",
      body: payload,
    }),
  comments: (trademarkId: string) =>
    apiFetch<TrademarkComment[]>(`/trademarks/${trademarkId}/comments`),
  postComment: (trademarkId: string, payload: TrademarkCommentCreate) =>
    apiFetch<TrademarkComment>(`/trademarks/${trademarkId}/comments`, {
      method: "POST",
      body: payload,
    }),
  commentCounts: () => apiFetch<Record<string, number>>("/trademarks/comments/counts"),
};

// ---- Contract Brain ------------------------------------------------------
export const brainApi = {
  search: (q: string, limit = 8) =>
    apiFetch<BrainSearchResponse>(
      `/contract-brain/search?q=${encodeURIComponent(q)}&limit=${limit}`,
    ),
  ask: (payload: {
    question: string;
    query_scope?: BrainScope;
    contract_id?: string;
  }) =>
    apiFetch<BrainQuery>("/contract-brain/ask", {
      method: "POST",
      body: payload,
    }),
  queries: (params: { contract_id?: string; limit?: number } = {}) =>
    apiFetch<BrainQuery[]>(`/contract-brain/queries${qs(params)}`),
  // A which/how-many answer, recomputed from the AI's reading so far.
  result: (id: string) =>
    apiFetch<BrainQuery>(`/contract-brain/queries/${id}/result`),
};

// ---- Tabular review ------------------------------------------------------
export const tabularApi = {
  list: () => apiFetch<TabularReview[]>("/tabular-reviews"),
  create: (payload: {
    name: string;
    contract_ids?: string[];
    columns: { name: string; prompt: string }[];
  }) =>
    apiFetch<TabularReview>("/tabular-reviews", {
      method: "POST",
      body: payload,
    }),
  get: (id: string) =>
    apiFetch<TabularReviewDetail>(`/tabular-reviews/${id}`),
  addColumns: (id: string, columns: { name: string; prompt: string }[]) =>
    apiFetch<TabularReviewDetail>(`/tabular-reviews/${id}/columns`, {
      method: "POST",
      body: { columns },
    }),
  addContracts: (id: string, contract_ids: string[]) =>
    apiFetch<TabularReviewDetail>(`/tabular-reviews/${id}/contracts`, {
      method: "POST",
      body: { contract_ids },
    }),
  rerunCell: (id: string, cellId: string) =>
    apiFetch(`/tabular-reviews/${id}/cells/${cellId}/rerun`, {
      method: "POST",
    }),
  chat: (id: string) =>
    apiFetch<TabularReviewChat[]>(`/tabular-reviews/${id}/chat`),
  sendChat: (id: string, message: string) =>
    apiFetch<TabularReviewChat>(`/tabular-reviews/${id}/chat`, {
      method: "POST",
      body: { message },
    }),
  exportXlsx: (id: string) =>
    apiDownload(
      `/tabular-reviews/${id}/export`,
      `tabular-review-${id}.xlsx`,
    ),
};

// ---- Search --------------------------------------------------------------
export const searchApi = {
  contracts: (params: Record<string, unknown>) =>
    apiFetch<ContractResponse[]>(`/search/contracts${qs(params)}`),
  text: (params: { q: string; contract_id?: string; limit?: number }) =>
    apiFetch<ContractTextSearchResult[]>(`/search/contract-text${qs(params)}`),
  clauses: (params: Record<string, unknown>) =>
    apiFetch<ClauseSearchResult[]>(`/search/clauses${qs(params)}`),
};

// ---- Notifications / jobs / admin / debug --------------------------------
export const notificationsApi = {
  list: () => apiFetch<Notification[]>("/notifications"),
  unreadCount: () => apiFetch<{ count: number }>("/notifications/unread-count"),
  markRead: (id: string) =>
    apiFetch<Notification>(`/notifications/${id}/read`, { method: "POST" }),
  markAllRead: () =>
    apiFetch<{ marked: number }>("/notifications/read-all", { method: "POST" }),
};

export const jobsApi = {
  /** Newest first. `limit`/`offset` page through every job; `status` narrows the list. */
  list: (params: { status?: JobStatus; limit?: number; offset?: number } = {}) =>
    apiFetch<JobRun[]>(`/jobs${qs(params)}`),
  /** Counts by status over ALL jobs (the list is only one page). */
  summary: () => apiFetch<JobCounts>("/jobs/summary"),
  cancel: (id: string) =>
    apiFetch<JobRun>(`/jobs/${id}/cancel`, { method: "POST" }),
  run: (id: string) => apiFetch<JobRun>(`/jobs/${id}/run`, { method: "POST" }),
};

export const aiUsageApi = {
  summary: (days = 30, traffic: AiUsageTraffic = "real") =>
    apiFetch<AiUsageSummary>(`/analytics/ai-usage${qs({ days, traffic })}`),
};

export const adminApi = {
  settings: () => apiFetch<AdminSetting[]>("/admin/settings"),
  upsert: (key: string, value: unknown, is_secret = false) =>
    apiFetch<AdminSetting>("/admin/settings", {
      method: "PUT",
      body: { key, value, is_secret },
    }),
};

export const debugApi = {
  configStatus: () => apiFetch<ConfigStatus>("/debug/config-status"),
};

// ---- External share (public, counterparty — no account) ------------------
// The passcode travels in a header, never the URL, so it can't end up in server or proxy logs.
function sharePasscode(passcode?: string): Record<string, string> {
  return passcode ? { "X-Share-Passcode": passcode } : {};
}
export const externalShareApi = {
  view: (token: string, passcode?: string) =>
    apiFetch<ExternalShareView>(`/external-shares/${token}`, {
      noRetry: true,
      headers: sharePasscode(passcode),
    }),
  comments: (token: string, passcode?: string) =>
    apiFetch<ExternalComment[]>(`/external-shares/${token}/comments`, {
      noRetry: true,
      headers: sharePasscode(passcode),
    }),
  addComment: (
    token: string,
    payload: { author_name?: string; body: string },
    passcode?: string,
  ) =>
    apiFetch<ExternalComment>(`/external-shares/${token}/comments`, {
      method: "POST",
      body: payload,
      noRetry: true,
      headers: sharePasscode(passcode),
    }),
  submit: (token: string, passcode?: string) =>
    apiFetch<{ submitted: boolean }>(`/external-shares/${token}/submit`, {
      method: "POST",
      body: {},
      noRetry: true,
      headers: sharePasscode(passcode),
    }),
};

// ---- Legal Intake ---------------------------------------------------------
const intakeQs = (o: Record<string, string | undefined>) => {
  const p = Object.entries(o).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v!)}`);
  return p.length ? `?${p.join("&")}` : "";
};

// Legal entities (ours) and counterparties (theirs) — the party register.
export const partiesApi = {
  entities: (q = "", includeInactive = false) =>
    apiFetch<LegalEntity[]>(`/legal-entities?q=${encodeURIComponent(q)}${includeInactive ? "&include_inactive=true" : ""}`),
  createEntity: (payload: Record<string, unknown>) =>
    apiFetch<LegalEntity>("/legal-entities", { method: "POST", body: payload }),
  updateEntity: (id: string, payload: Record<string, unknown>) =>
    apiFetch<LegalEntity>(`/legal-entities/${id}`, { method: "PATCH", body: payload }),
  counterparties: (q = "", includeInactive = false, limit = 20) =>
    apiFetch<Counterparty[]>(`/counterparties?q=${encodeURIComponent(q)}&limit=${limit}${includeInactive ? "&include_inactive=true" : ""}`),
  createCounterparty: (payload: Record<string, unknown>) =>
    apiFetch<Counterparty>("/counterparties", { method: "POST", body: payload }),
  updateCounterparty: (id: string, payload: Record<string, unknown>) =>
    apiFetch<Counterparty>(`/counterparties/${id}`, { method: "PATCH", body: payload }),
};

export const intakeApi = {
  // the request forms' questions (labels, options, show-when rules)
  forms: () => apiFetch<RequestFormDef[]>("/intake/forms"),

  // agreement-wizard drafts (private to the current user)
  listDrafts: () => apiFetch<IntakeDraft[]>("/intake/drafts"),
  createDraft: (payload: Record<string, unknown>) =>
    apiFetch<IntakeDraft>("/intake/drafts", { method: "POST", body: payload }),
  updateDraft: (id: string, payload: Record<string, unknown>) =>
    apiFetch<IntakeDraft>(`/intake/drafts/${id}`, { method: "PUT", body: payload }),
  deleteDraft: (id: string) => apiFetch<void>(`/intake/drafts/${id}`, { method: "DELETE" }),

  // requests
  list: (statusFilter?: string) =>
    apiFetch<IntakeRequest[]>(`/intake/requests${intakeQs({ status_filter: statusFilter })}`),
  mine: () => apiFetch<IntakeRequest[]>("/intake/requests/mine"),
  pool: () => apiFetch<IntakeRequest[]>("/intake/requests/pool"),
  get: (id: string) => apiFetch<IntakeRequest>(`/intake/requests/${id}`),
  create: (payload: Record<string, unknown>) =>
    apiFetch<IntakeRequestCreateResult>("/intake/requests", { method: "POST", body: payload }),
  update: (id: string, payload: Record<string, unknown>) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}`, { method: "PATCH", body: payload }),
  triage: (id: string, payload: Record<string, unknown>) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}/triage`, { method: "POST", body: payload }),
  assignToMe: (id: string) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}/assign-to-me`, { method: "POST" }),
  suggestFlow: (id: string) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}/suggest-flow`, { method: "POST" }),

  // handoff / custody
  handoff: (id: string, payload: Record<string, unknown>) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}/handoff`, { method: "POST", body: payload }),
  handoffs: (id: string) => apiFetch<IntakeHandoff[]>(`/intake/requests/${id}/handoffs`),
  activity: (id: string) => apiFetch<RequestActivity>(`/intake/requests/${id}/activity`),
  // answers only (field values, missing-info answers): the requester may save these on their own request
  answer: (id: string, payload: { field_values?: Record<string, unknown>; missing_info_answers?: Record<string, string>; description?: string }) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}/answers`, { method: "POST", body: payload }),
  // comments on the request itself (a request with a workflow also has the run's comments)
  comments: (id: string) => apiFetch<RequestComment[]>(`/intake/requests/${id}/comments`),
  addComment: (id: string, body: string) =>
    apiFetch<RequestComment>(`/intake/requests/${id}/comments`, { method: "POST", body: { body } }),
  counterparty: (id: string) =>
    apiFetch<RequestCounterparty>(`/intake/requests/${id}/counterparty`),
  requestSummary: (id: string) =>
    apiFetch<RequestSummary>(`/intake/requests/${id}/summary`),

  // tasks
  tasks: (id: string) => apiFetch<IntakeTask[]>(`/intake/requests/${id}/tasks`),
  createTask: (id: string, payload: Record<string, unknown>) =>
    apiFetch<IntakeTask>(`/intake/requests/${id}/tasks`, { method: "POST", body: payload }),
  updateTask: (taskId: string, payload: Record<string, unknown>) =>
    apiFetch<IntakeTask>(`/intake/tasks/${taskId}`, { method: "PATCH", body: payload }),
  deleteTask: (taskId: string) => apiFetch<void>(`/intake/tasks/${taskId}`, { method: "DELETE" }),
  logEffort: (taskId: string, minutes: number) =>
    apiFetch<IntakeTask>(`/intake/tasks/${taskId}/effort?minutes=${minutes}`, { method: "POST" }),

  // work + people
  myWork: () => apiFetch<IntakeMyWork>("/intake/my-work"),
  assignees: () => apiFetch<IntakeAssignee[]>("/intake/assignees"),

  // approval ladder
  approvalPreview: (body: Record<string, unknown>) =>
    apiFetch<IntakeApprovalPreview>("/intake/approval-preview", { method: "POST", body }),
  approvalChain: (id: string) =>
    apiFetch<IntakeApprovalRung[]>(`/intake/requests/${id}/approval-chain`),
  approvalSummary: (id: string, approvalRequestId?: string) =>
    apiFetch<ApprovalSummary>(
      `/intake/requests/${id}/approval-summary` +
        (approvalRequestId ? `?approval_request_id=${encodeURIComponent(approvalRequestId)}` : ""),
    ),

  // channel sync — Gmail intake polling (email → request)
  gmailSync: () =>
    apiFetch<{ status: string; fetched?: number; filed?: unknown[]; skipped?: unknown[]; note?: string }>(
      "/intake/gmail-sync", { method: "POST" }),

  // promote
  promote: (id: string, target: "contract", targetId: string) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}/promote`, {
      method: "POST", body: { target, target_id: targetId } }),
  draftContract: (id: string) =>
    apiFetch<DraftContractResult>(`/intake/requests/${id}/draft-contract`, { method: "POST" }),
  ingestAttachment: (id: string) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}/ingest-attachment`, { method: "POST" }),

  // SLA
  slaLegs: (id: string) => apiFetch<IntakeSlaLegs>(`/intake/requests/${id}/sla`),
  pause: (id: string, paused: boolean) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}/pause?paused=${paused}`, { method: "POST" }),
  slaOps: () => apiFetch<IntakeSlaOps>("/intake/sla-ops"),
  slaScan: () => apiFetch<{ escalated: number; breached: number; downgraded: number; completed: number }>(
    "/intake/sla-scan", { method: "POST" }),

  // teams
  teams: () => apiFetch<IntakeTeam[]>("/intake/teams"),
  createTeam: (payload: Record<string, unknown>) =>
    apiFetch<IntakeTeam>("/intake/teams", { method: "POST", body: payload }),
  updateTeam: (id: string, payload: Record<string, unknown>) =>
    apiFetch<IntakeTeam>(`/intake/teams/${id}`, { method: "PATCH", body: payload }),
  deleteTeam: (id: string) => apiFetch<void>(`/intake/teams/${id}`, { method: "DELETE" }),

  screen: (id: string) =>
    apiFetch<Record<string, unknown>>(`/intake/requests/${id}/screen`, { method: "POST" }),
  documents: (id: string) =>
    apiFetch<IntakeDocument[]>(`/intake/requests/${id}/documents`),
  uploadDocument: (id: string, payload: { filename: string; mime_type: string; content_b64: string }) =>
    apiFetch<IntakeDocument>(`/intake/requests/${id}/documents`, { method: "POST", body: payload }),
  setParties: (id: string, parties: { name: string; role: string; is_person?: boolean }[]) =>
    apiFetch<IntakeRequest>(`/intake/requests/${id}/parties`, { method: "PUT", body: { parties } }),
};
