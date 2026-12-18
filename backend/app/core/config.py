from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator

try:
    from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
except ImportError as exc:  # only when run outside the project's environment
    raise ImportError(
        f"This Python environment doesn't match the backend's locked dependencies ({exc}). "
        "Run the command inside the backend container (docker compose exec backend ...), "
        "or create a virtual environment and install backend/requirements.lock into it."
    ) from exc


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Clean Room Legal CLM"
    environment: str
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    # Comma-separated. Override per-environment; no wildcard in production.
    # https://localhost:3001 is the local Word add-in dev server (word-addin/).
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000,https://localhost:3001"
    # Pinned CORS — '*' is rejected when allow_credentials is true anyway, but
    # we also keep the verb/header lists explicit so we can audit the surface.
    cors_allow_methods: str = "GET,POST,PATCH,PUT,DELETE,OPTIONS"
    # CSRF is already handled by the refresh cookie's SameSite attribute (see
    # refresh_cookie_samesite below) — no X-CSRF-Token header is generated or
    # checked anywhere, so advertising one here would be decorative and
    # misleading about what actually protects this app.
    cors_allow_headers: str = "Authorization,Content-Type,X-Request-ID,X-Share-Passcode"
    allowed_hosts: str = "*"
    force_https: bool = False

    # No hardcoded dev default: a missing DATABASE_URL must fail fast at
    # construction time rather than silently pointing at a throwaway DB.
    database_url: str
    redis_url: str = "redis://localhost:6379/0"
    storage_root: Path = Path("./.local-contract-storage")

    # SQLAlchemy connection pool. Conservative per-worker defaults; size up via
    # env for a multi-worker production deployment with a generous DB max_conn.
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_recycle_seconds: int = 1800
    db_pool_timeout_seconds: int = 30
    # See database.py: ends a session idle inside a transaction this long (ms).
    db_idle_transaction_timeout_ms: int = 360_000

    secret_key: str = "change-me-before-production"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 30
    setup_token: str = "local-setup-token"

    # Refresh tokens are issued as HttpOnly cookies. The legacy JSON body
    # field is preserved for backwards-compat with existing API clients but
    # disabled in production by default — flip on only for trusted backends.
    refresh_cookie_name: str = "aegis_refresh"
    refresh_cookie_path: str = "/api/v1/auth"
    refresh_cookie_samesite: str = "lax"  # "strict" once frontend is fully cookie-aware
    refresh_cookie_secure: bool = False  # set true in production
    expose_refresh_token_in_body: bool = True  # legacy clients; turn off in prod

    # Rate limiting (slowapi). "5/minute" style strings.
    rate_limit_login: str = "10/minute"
    rate_limit_refresh: str = "30/minute"
    rate_limit_password_reset: str = "5/minute"
    rate_limit_invitation_accept: str = "5/minute"
    # F-02: unauthenticated, token-bearing approval endpoint. Kept tight.
    rate_limit_token_decision: str = "5/minute"
    # Streaming assistant / contract upload / generic AI-skill endpoints. These
    # are heavier than auth calls so they get their own buckets.
    rate_limit_assistant_stream: str = "10/minute"
    rate_limit_contract_upload: str = "20/minute"
    rate_limit_ai_skill: str = "20/minute"
    # Public intake webhooks (email relay, Teams bot). Shared-secret /
    # HMAC authenticated, but unauthenticated as far as the limiter is
    # concerned, so they key on the client IP.
    rate_limit_intake_webhook: str = "30/minute"
    # Agent intake API (API-key callers, MCP server). Stacked windows use ";".
    rate_limit_intake_create: str = "10/minute;100/hour"
    rate_limit_intake_read: str = "120/minute;3000/hour"
    rate_limit_intake_document: str = "30/minute;300/hour"
    rate_limit_enabled: bool = True

    # Default SLA for approval requests. Used to populate ApprovalRequest.due_at
    # so overdue-approval sweeps are meaningful.
    approval_default_due_days: int = 7

    # When True, password reset tokens are echoed back in the API response —
    # convenient for local dev when MOCK_RESEND is on, dangerous anywhere else.
    # Default false; legacy local environments can override via env.
    expose_password_reset_token_in_response: bool = False

    # Per-request audit logging (RequestLog). Query strings are redacted to
    # avoid persisting tokens / passcodes / share secrets that occasionally
    # show up in URLs.
    request_log_redact_query: bool = True
    request_log_sensitive_query_keys: str = "token,passcode,refresh_token,access_token,api_key,setup_token"

    # Async batched writer for the RequestLog table. When True, the middleware
    # enqueues each log row and a background daemon thread flushes them in
    # batches via bulk_insert_mappings — collapsing one INSERT-per-request into
    # one per N requests or per interval. Set False to restore the synchronous
    # per-request write (one extra DB round-trip per API call).
    request_log_async_enabled: bool = True
    request_log_batch_size: int = 50
    request_log_flush_interval_seconds: float = 2.0
    # Bounded queue so a slow writer can't grow memory unboundedly. Overflow
    # falls back to inline write rather than dropping the row.
    request_log_queue_max_items: int = 10_000

    allowed_mime_types: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "application/pdf",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/msword",
            "text/plain",
            "image/png",
            "image/jpeg",
        ]
    )
    max_upload_size_bytes: int = 50 * 1024 * 1024

    claude_api_key: str | None = None
    # Needed only with an organization-wide API key (valid for all workspaces): Anthropic
    # then refuses any request that doesn't name its workspace. A workspace key needs none.
    claude_workspace_id: str | None = None
    claude_model: str = "claude-sonnet-4-6"
    # Mock integrations default OFF — production-safe. Local dev opts back in
    # explicitly via MOCK_* env (see .env.example / tests/conftest.py).
    mock_claude: bool = False
    # Clean-room compliance guardrails (app/ai/guardrail_service.py). The heuristic
    # screen always runs; the NeMo LLM self-check rail runs unless MOCK_GUARDRAILS is
    # on (CI/dev without a key). fail_closed: a rail error BLOCKS the request.
    mock_guardrails: bool = False
    guardrails_fail_closed: bool = True
    # Claude model the NeMo guardrails run on; no default: set GUARDRAILS_MODEL in .env.
    guardrails_model: str
    ai_store_raw_outputs: bool = False
    ai_max_tool_iterations: int = 8
    ai_default_temperature: float = 0.0
    # After a playbook review, the AI drafts a suggested change for every issue that has
    # none, in a background job (contract_files/issue_fixes.py): one AI request per issue.
    # This is the switch for that cost and for suggestions nobody asked for one by one.
    # Off: nothing is drafted until someone clicks "Draft fix with AI" / "Draft fixes for all".
    auto_draft_issue_fixes: bool = True
    # The most issues one job drafts. The rest wait for a click, so a very long review can't
    # hold a worker for minutes or spend without bound.
    auto_draft_max_issues: int = 8
    # Anthropic prompt caching: cache the (large, static) system prompt + tool
    # schemas so they aren't re-billed at full price on every turn and every
    # tool-loop iteration. Cheap cache reads instead of full input tokens.
    ai_prompt_caching: bool = True

    # Retrieval quality (Contract Brain / Search). All default to the current
    # local, no-key behavior; set the provider + key to activate.
    #   embedding_provider: "local" (bge-small, 384-dim) | "voyage" (voyage-law-2,
    #     1024-dim — legal-domain embeddings). Switching to voyage requires the
    #     1024-dim migration + a full re-embed (see docs) since pgvector columns
    #     are fixed-dimension.
    embedding_provider: str = "local"
    voyage_api_key: str | None = None
    voyage_embedding_model: str = "voyage-law-2"
    # If local embeddings (fastembed) are unavailable, refuse to write meaningless
    # random vectors — raise so the job fails loudly instead of poisoning the
    # index. Set True only in CI/bare shells that knowingly want mock vectors.
    allow_mock_embeddings: bool = False
    #   rerank_provider: "local" (fastembed cross-encoder, no key — the default so
    #     the second-stage reranker is actually on) | "cohere" | "voyage" | "none".
    #     Over-fetches candidates then reranks with a cross-encoder to the top N.
    rerank_provider: str = "local"
    rerank_model_local: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    cohere_api_key: str | None = None
    cohere_rerank_model: str = "rerank-english-v3.0"
    voyage_rerank_model: str = "rerank-2"
    #   contextual_chunking: prepend a short "[Contract: title]" context marker to
    #     each embedded chunk so passages disambiguate across contracts (free).
    #     On by default: contracts are full of near-identical boilerplate, so an
    #     un-tagged chunk can't be told apart from the same clause in 50 other
    #     contracts — the dominant retrieval failure on legal corpora. Only the
    #     EMBEDDED text is prefixed; the chunk shown to the user stays clean.
    #     Turning this on mid-life leaves a mixed corpus (old vectors unprefixed,
    #     new ones prefixed) — run backfill_embeddings to re-embed.
    contextual_chunking: bool = True

    # Per-stage lifecycle SLAs (days). The daily sweep notifies the contract
    # owner when a stage SLA is breached and escalates to org admins after
    # sla_escalation_after_days more days. Format: "stage:days,stage:days".
    # NDA fast-lane: a low-risk NDA under the value cap with no open
    # high-severity deviations skips Approval entirely (straight to Signature),
    # with a full audit trail. The Ironclad-style "routine contracts route
    # themselves" behavior.
    nda_fast_lane_enabled: bool = True
    nda_fast_lane_max_value: float = 50_000.0

    stage_sla_days: str = "intake:3,drafting:7,review:7,approval:3,signature:5"
    sla_escalation_after_days: int = 3

    reducto_api_key: str | None = None
    mock_reducto: bool = False
    # Contract currency when a request states none (the agreement forms have no
    # currency field).
    default_currency: str = "INR"


    resend_api_key: str | None = None
    resend_from_email: str = "legal-clm@example.com"
    mock_resend: bool = False

    sendgrid_api_key: str | None = None
    sendgrid_from_email: str = "legal-clm@example.com"
    # Copied on every outbound SendGrid email (visibility into what the app
    # is sending); unset = no CC. Skipped automatically when it equals the
    # primary recipient, so nobody gets duplicated in their own inbox.
    sendgrid_cc_email: str | None = None
    mock_sendgrid: bool = False

    # eCourtsIndia court-record sync (app/integrations/ecourts.py is the only caller).
    # court_sync_enabled is the go-live gate: off by default in every environment, so a
    # production deploy makes no provider call until an admin turns it on at deploy level.
    mock_ecourts: bool = False
    court_sync_enabled: bool = False
    # Notice alert emails (app/notices/alerts.py). Off = the in-app alert still appears, the
    # queued email is marked "skipped" and never sent (it does not pile up to flood later).
    notice_emails_enabled: bool = True
    ecourts_api_key: str | None = None
    ecourts_base_url: str = "https://webapi.ecourtsindia.com/api/partner/"
    ecourts_plan: Literal["payg", "enterprise"] = "payg"
    ecourts_timeout_seconds: float = 30.0
    # Held under the provider's 100/min and 3,000/h limits.
    ecourts_rate_per_minute: int = 90
    ecourts_rate_per_hour: int = 2800
    # Flip once the provider confirms Supreme Court lookup (FR-050).
    ecourts_supreme_court_matching: bool = False
    # Days a workflow "Send to counterparty" share link stays valid (it also
    # expires immediately when the counterparty clicks Submit).
    counterparty_link_expiry_days: int = 7

    # Public base URL of the web app, used to build clickable links in emails
    # (e.g. one-click Approve/Reject). Override via APP_BASE_URL in production.
    app_base_url: str = "http://localhost:4173"

    docusign_integration_key: str | None = None
    docusign_user_id: str | None = None
    docusign_account_id: str | None = None
    docusign_private_key_path: str | None = None
    docusign_oauth_base_url: str = "https://account-d.docusign.com"
    docusign_rest_base_url: str = "https://demo.docusign.net/restapi"
    docusign_connect_hmac_key: str | None = None
    mock_docusign: bool = False

    # The Word editor in the contract page: ONLYOFFICE Docs, run as its own
    # service. Off while `onlyoffice_url` (as the browser reaches it) is unset.
    onlyoffice_url: str | None = None
    # How the backend reaches the editor, and how the editor reaches the
    # backend to fetch a file and hand back a saved one.
    onlyoffice_internal_url: str = "http://onlyoffice"
    onlyoffice_callback_base_url: str = "http://backend:8000"
    # Shared with the editor: it signs every callback with it, and trusts only
    # configs signed with it.
    onlyoffice_jwt_secret: str | None = None

    # Legal Intake channel ingestion (all optional; features are
    # inert until configured). Webhook auth fails CLOSED in production.
    intake_webhook_secret: str | None = None
    intake_teams_secret: str | None = None
    intake_graph_tenant_id: str | None = None
    intake_graph_client_id: str | None = None
    intake_graph_client_secret: str | None = None
    intake_graph_mailbox: str | None = None  # e.g. legal@company.com
    intake_mailbox_auto_ack: bool = False
    intake_gmail_address: str | None = None  # Gmail account to sync, e.g. legal@gmail.com
    intake_gmail_app_password: str | None = None  # 16-char Google App Password (not the account password)
    intake_gmail_folder: str = "INBOX"
    intake_gmail_max_messages: int = 20  # cap per sync click
    # Non-production-ready agents stay hidden unless demo agents are enabled,
    # so users never see fabricated analysis in production. Defaults off like
    # every other unsafe flag here; dev turns it back on in the compose override.
    intake_demo_agents: bool = False

    verbose_debug_logging: bool = False
    allow_dev_reset: bool = False
    dev_seed_admin_email: str = "admin@example.com"
    dev_seed_admin_password: str = "local-dev-password"

    # Retries for the OTHER providers (DocuSign, SendGrid, Resend: app/integrations/_http_retry.py) and the exam's batch
    # calls. The Claude client does not use these: it has its own policy below.
    claude_max_retries: int = 3
    claude_retry_initial_backoff_seconds: float = 1.0
    claude_retry_max_backoff_seconds: float = 30.0

    # The Claude client's retry policy (app/core/retry_policy.py has the whole budget in one table). A call made inside
    # a background job is patient: its worker slot is already spoken for, and a failed job can be retried. Any other
    # call (a person is waiting on a request, a thread is held) gives up fast.
    claude_retry_tries: int = 5  # patient: total tries when the provider says no right away
    claude_retry_budget_seconds: float = 45.0  # patient: the most one call may spend sleeping between tries
    claude_retry_inline_tries: int = 2
    claude_retry_inline_budget_seconds: float = 5.0
    claude_retry_base_wait_seconds: float = 2.0  # waits double from here (2, 4, 8, 16) when no Retry-After is sent
    claude_retry_deadline_seconds: float = 240.0  # no new try begins past this, counting time inside tries

    # The daily check that every Active contract's obligations were really read (app/obligations/extraction_sweep.py).
    # Telling people about a problem costs nothing and is on. STARTING a paid read of a contract nobody ever read spends
    # real tokens, so it is off until someone chooses it (the dev stack uses a real key): set it in production on purpose.
    obligation_audit_notify: bool = True
    obligation_audit_start_jobs: bool = False

    # Claude spend guardrails. Per-org daily token budget (input+output) and a
    # hard ceiling on max_tokens for any single request so a runaway prompt
    # can't blow the budget in one call.
    claude_daily_token_cap_per_org: int = 5_000_000
    claude_max_tokens_ceiling: int = 16000

    # Upload pipeline safety nets.
    upload_stream_chunk_bytes: int = 1024 * 1024  # 1 MB chunks
    pdf_max_extracted_text_bytes: int = 8 * 1024 * 1024  # 8 MB cap per contract

    # Intake SLA clock. Measured in BUSINESS hours by default: a request filed
    # at 17:00 on Friday with a 24-hour SLA is not overdue on Saturday, when
    # nobody is working. Turn the switch off for a team that genuinely runs a
    # round-the-clock desk.
    #
    # ponytail: no holiday calendar — weekends and nights are the bulk of the
    # error, and holidays need a per-jurisdiction source. Add a date set to
    # BusinessCalendar and skip those days in `_windows` when one exists.
    intake_business_hours_enabled: bool = True
    intake_business_timezone: str = "UTC"
    intake_business_day_start_hour: int = 9
    intake_business_day_end_hour: int = 17
    intake_business_days: str = "0,1,2,3,4"  # Monday=0 … Sunday=6
    # Used when a request type does not set its own.
    intake_default_sla_hours: int = 24

    # Object storage backend. "local" writes under storage_root (default,
    # dev-friendly); "s3" targets the bucket/endpoint/region below.
    storage_backend: str = "local"  # "local" | "s3"
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None
    s3_region: str | None = None
    # Local disk only works when every instance sees the same files, so production
    # refuses it unless a single-host deployment opts in.
    allow_local_storage_in_production: bool = False

    # Turns every permission check into an unconditional pass (see
    # core/rbac.has_permission). It exists so local dev can click through every
    # screen without seeding roles; it makes each authenticated user an org
    # admin, so validate_runtime_settings() refuses to boot production with it.
    disable_rbac: bool = False

    # Optional ClamAV antivirus scan on upload. Off by default so local dev
    # and CI don't need a clamd sidecar; the host/port target a clamd daemon.
    enable_clamav: bool = False
    clamav_host: str = "clamav"
    clamav_port: int = 3310

    # Sentry error reporting. Unset DSN disables it entirely; PII is never sent.
    sentry_dsn: str | None = None
    sentry_traces_sample_rate: float = 0.05

    # Prometheus metrics endpoint (/metrics). Off by default.
    enable_metrics: bool = False

    # CORS preflight cache lifetime (seconds) sent as Access-Control-Max-Age.
    cors_max_age_seconds: int = 600

    # Trademarks module — external similarity-search providers. All optional;
    # search-similar degrades a source to "not_configured" rather than failing
    # the whole request when a key is absent (see app/trademarks/providers/).
    signa_api_key: str | None = None
    signa_base_url: str = "https://api.signa.so/v1/trademarks"
    signa_offices: str = ""
    signa_timeout_seconds: float = 5.0
    mock_signa: bool = True

    tmsearch_api_key: str | None = None
    tmsearch_base_url: str = "https://tmsearch.ai/api/search/"
    tmsearch_timeout_seconds: float = 10.0
    mock_tmsearch: bool = True

    search_provider: str = "serper_dev"
    search_provider_api_key: str | None = None
    search_provider_timeout_seconds: float = 5.0
    mock_serper: bool = True
    # Masks profane/abusive web (Serper) trademark results until the user reveals them.
    # Must stay on in production (no LLM guardrail covers web search output).
    trademark_web_masking_enabled: bool = True

    trademark_internal_search_top_k: int = 10
    trademark_internal_search_timeout_seconds: float = 5.0
    trademark_risk_threshold_high: float = 0.85
    trademark_risk_threshold_medium: float = 0.60

    # ip_india_journal vision extraction template — renders a PDF page to a
    # PNG and asks Claude (via app.integrations.claude.ClaudeClient) to read
    # it. Degrades gracefully (empty entries) when mock_claude is on / no key.
    trademark_vision_render_dpi: int = 200

    @field_validator("allowed_mime_types", mode="before")
    @classmethod
    def parse_mime_types(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("environment")
    @classmethod
    def environment_must_be_explicit(cls, value: str) -> str:
        normalized = (value or "").strip().lower()
        if not normalized:
            raise ValueError("ENVIRONMENT must be set explicitly")
        return normalized


def validate_runtime_settings(settings: Settings) -> None:
    # A ceiling under a skill's own budget cuts that skill's answers off, and a cut-off answer stores
    # nothing (the env templates once shipped 8000 while extraction needs more). Every environment,
    # not just production: dev copies the same template. Lazy import - the registry reads settings.
    ceiling = settings.claude_max_tokens_ceiling
    if ceiling > 0:
        from app.ai.gateway.features import feature_registry

        clamped = sorted(f.key for f in feature_registry.all() if f.max_tokens > ceiling)
        if clamped:
            raise RuntimeError(
                f"CLAUDE_MAX_TOKENS_CEILING={ceiling} is below what {', '.join(clamped)} need; "
                "raise it, or unset it for the default"
            )
    env = settings.environment.lower()
    if env in {"local", "development", "dev", "test"}:
        return
    if env not in {"production", "prod", "staging", "stage"}:
        raise RuntimeError(
            "Unknown ENVIRONMENT value; use local/development/test/staging/production"
        )
    insecure_values = []
    if settings.secret_key == "change-me-before-production" or len(settings.secret_key) < 32:
        insecure_values.append("SECRET_KEY")
    if settings.setup_token == "local-setup-token" or len(settings.setup_token) < 24:
        insecure_values.append("SETUP_TOKEN")
    enabled_mocks = [
        name
        for name, on in (
            ("MOCK_CLAUDE", settings.mock_claude),
            ("MOCK_GUARDRAILS", settings.mock_guardrails),
            ("MOCK_DOCUSIGN", settings.mock_docusign),
            ("MOCK_REDUCTO", settings.mock_reducto),
            ("MOCK_RESEND", settings.mock_resend),
            ("MOCK_SENDGRID", settings.mock_sendgrid),
            ("MOCK_SIGNA", settings.mock_signa),
            ("MOCK_TMSEARCH", settings.mock_tmsearch),
            ("MOCK_SERPER", settings.mock_serper),
            ("MOCK_ECOURTS", settings.mock_ecourts),
        )
        if on
    ]
    problems = []
    if insecure_values:
        problems.append(f"replace {', '.join(insecure_values)}")
    if enabled_mocks:
        problems.append(f"disable mock integrations {', '.join(enabled_mocks)}")
    if not settings.guardrails_fail_closed:
        problems.append("enable GUARDRAILS_FAIL_CLOSED")

    # Security flags that must be tightened before going live.
    # DISABLE_RBAC makes every authenticated user an org admin, which also
    # disables confidentiality/MAC clearance checks that route through
    # is_org_admin(). Never serve real tenants with it on.
    if settings.disable_rbac:
        problems.append("disable DISABLE_RBAC (every user is an org admin while it is on)")
    # Same class as the MOCK_* flags above: random vectors are written silently
    # (embeddings.py only warns), so every retrieval and every cited answer built
    # on them is noise that still looks like a real embedding.
    if settings.allow_mock_embeddings:
        problems.append("disable ALLOW_MOCK_EMBEDDINGS (writes meaningless vectors)")
    # Web search output bypasses the LLM guardrails; this mask is the only profanity screen for it.
    if not settings.trademark_web_masking_enabled:
        problems.append("enable TRADEMARK_WEB_MASKING_ENABLED (web results would show profanity unmasked)")
    # With the editor on, this secret is all that makes a save callback
    # trustworthy; the local default is published in docker-compose.override.yml.
    if settings.onlyoffice_url and (
        not settings.onlyoffice_jwt_secret
        or settings.onlyoffice_jwt_secret == "aegis-dev-onlyoffice-secret-local-only"
        or len(settings.onlyoffice_jwt_secret) < 32
    ):
        problems.append("set a real ONLYOFFICE_JWT_SECRET (32+ chars) or unset ONLYOFFICE_URL")
    # The not-production-ready gate in intake/agents.py is a no-op while this is
    # on, so a demo agent added later would reach real tenants by default.
    if settings.intake_demo_agents:
        problems.append("disable INTAKE_DEMO_AGENTS (unhides not-production-ready agents)")
    if settings.expose_password_reset_token_in_response:
        problems.append("disable EXPOSE_PASSWORD_RESET_TOKEN_IN_RESPONSE")
    if settings.expose_refresh_token_in_body:
        problems.append("disable EXPOSE_REFRESH_TOKEN_IN_BODY (cookies only)")
    if not settings.refresh_cookie_secure:
        problems.append("enable REFRESH_COOKIE_SECURE")
    if settings.refresh_cookie_samesite.lower() not in {"strict", "lax"}:
        problems.append("set REFRESH_COOKIE_SAMESITE to 'strict' or 'lax'")
    if "*" in {h.strip() for h in settings.allowed_hosts.split(",")}:
        problems.append("set ALLOWED_HOSTS to a non-wildcard list")
    if "*" in settings.cors_origins.split(","):
        problems.append("set CORS_ORIGINS to an explicit list")
    # The limiter runs with swallow_errors=True, so a typo in a limit string
    # would silently disable that limit rather than fail loudly.
    if not settings.rate_limit_enabled:
        problems.append("enable RATE_LIMIT_ENABLED")
    from limits import parse_many

    for name, value in (
        ("RATE_LIMIT_INTAKE_CREATE", settings.rate_limit_intake_create),
        ("RATE_LIMIT_INTAKE_READ", settings.rate_limit_intake_read),
        ("RATE_LIMIT_INTAKE_DOCUMENT", settings.rate_limit_intake_document),
    ):
        try:
            parsed = parse_many(value)
        except Exception:
            parsed = []
        if not parsed:
            problems.append(f"set {name} to a valid limit string (e.g. 10/minute;100/hour)")

    # Files on one machine's disk 404 on every other instance and vanish with the
    # volume, so production needs shared object storage (or a single-host opt-in).
    backend = settings.storage_backend.lower()
    if backend == "local" and not settings.allow_local_storage_in_production:
        problems.append(
            "set STORAGE_BACKEND=s3 (or ALLOW_LOCAL_STORAGE_IN_PRODUCTION=true for a single-host deployment)"
        )
    if backend == "s3" and not settings.s3_bucket:
        problems.append("set S3_BUCKET (required when STORAGE_BACKEND=s3)")

    # With the gate on and no key every court call fails auth and blocks the provider.
    if settings.court_sync_enabled and not settings.mock_ecourts and not settings.ecourts_api_key:
        problems.append("set ECOURTS_API_KEY (required when COURT_SYNC_ENABLED is on)")
    if not settings.ecourts_base_url.lower().startswith("https://"):
        problems.append("ECOURTS_BASE_URL must be https")
    # When DocuSign is live (not mocked) the Connect webhook MUST verify its
    # HMAC signature, otherwise anyone can forge envelope status callbacks.
    if not settings.mock_docusign and not settings.docusign_connect_hmac_key:
        problems.append("set DOCUSIGN_CONNECT_HMAC_KEY (required when MOCK_DOCUSIGN is off)")
    # Reminders and renewal alerts are emailed through Resend. With no key every send raises, and the
    # example.com sender is refused by Resend - either way owners hear nothing while the sweep runs.
    if not settings.resend_api_key:
        problems.append("set RESEND_API_KEY (reminders and renewal alerts are emailed through it)")
    if settings.resend_from_email.lower().endswith("@example.com"):
        problems.append("set RESEND_FROM_EMAIL to a sender on your verified domain")
    # Public links must not point at a developer's loopback address in prod.
    if settings.app_base_url.lower().startswith("http://localhost"):
        problems.append("set APP_BASE_URL to a public https URL (not http://localhost)")

    if problems:
        raise RuntimeError("Insecure production configuration: " + "; ".join(problems))


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.storage_root.mkdir(parents=True, exist_ok=True)
    return settings


settings = get_settings()
