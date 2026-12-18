# OWASP Top 10 review: AEGIS Legal CLM

**Date:** 2026-12-17 · **Branch:** `drl-saket-v2` (working tree, including uncommitted changes)
**Scope:** FastAPI backend (`backend/app`), Next.js frontend (`frontend/src`), production deploy config (`deploy/`)
**Method:** I read the code directly, used an AST scan of all ~440 routes to check how each one is authenticated, grepped for known dangerous patterns, and ran `npm audit` and `pip-audit` against the lockfiles. Nothing was exploited against a running system. Read this as a code and config review, not a penetration test.

---

## Summary

| # | Finding | OWASP | Severity |
|---|---|---|---|
| 1 | Prod compose publishes Postgres (hard-coded password) and Redis (no auth) on every host interface | A05 | **Critical** |
| 2 | Next.js 15.5.25 has known advisories: cross-client response disclosure, cache poisoning, DoS (the critical RCE is not reachable here) | A06 | **High** |
| 3 | pypdf 6.19.0 + Pillow 12.3.0 parse untrusted PDFs and have known DoS and memory-corruption bugs | A06 | **High** |
| 4 | In the Docker prod setup, IP-based rate limiting falls back to one shared bucket for all clients (proxy IP not trusted) | A05 / A07 | Medium |
| 5 | No MFA and no per-account lockout. Login is protected only by a per-IP limit | A07 | Medium |
| 6 | No script Content-Security-Policy on the frontend, and the access token is kept in `localStorage` | A05 | Medium |
| 7 | Intake webhooks accept unauthenticated requests when `ENVIRONMENT=prod`/`staging` and no secret is set | A07 / A05 | Medium |
| 8 | The production config guard does not require HTTPS/HSTS, `DEBUG=false`, malware scanning or a real DB password | A05 | Medium |
| 9 | API keys never expire and carry the user's full permissions | A07 | Low–Medium |
| 10 | Secrets in `admin_setting` (`is_secret`) and contract files on the local volume are stored unencrypted | A02 | Low–Medium |
| 11 | Uploads are not malware-scanned by default (`ENABLE_CLAMAV=false`, `clamd` not in image) | A08 / A04 | Low–Medium |
| 12 | Share-link passcode lockout is per token+IP and stops working (allows requests) if Redis is down. Shares can have no expiry | A07 | Low |
| 13 | Bearer tokens sit in URLs (`/approvals/review/{token}`, editor `?token=`) and end up in nginx access logs | A09 / A02 | Low |
| 14 | The editor save callback re-checks read access, not edit access | A01 | Low |
| 15 | `revisions.unmarked_view` reads `word/document.xml` with no zip-bomb limit | A04 | Low |
| 16 | Remaining dependency advisories (PyJWT, urllib3, certifi, anyio, dompurify, postcss, sharp…) | A06 | Low |
| 17 | CI actions are pinned by tag, not commit SHA. `docx-preview` is an unused dependency | A08 | Low |
| 18 | No alerting on login-failure spikes. The client-log endpoint is unauthenticated (rate-limited) | A09 | Info |

**Categories with no findings:** A03 Injection and A10 SSRF. Object-level access control (A01) was solid everywhere I sampled.

---

## What is already done well

These are worth keeping. Several of them are better than what is typical:

- **Authentication coverage:** 228 routes use `require_permission`/`require_screen_level` and 16 more require a logged-in user. Only **22 routes are public**. Every one of them is meant to be public, and each has its own check: an HMAC, a shared secret, a hashed single-use token, a signed JWT, or it is a health probe.
- **Object-level access (IDOR):** `get_contract_for_user` checks org, soft-delete, walls, clearance and grants, and returns 404 rather than 403 so callers cannot probe which contracts exist. Search and retrieval use `accessible_contract_filter` inside the SQL. Notices go through `get_visible_notice`, notifications through `_mine()`, and assistant sessions are filtered by owner. Every contract-scoped route I traced runs through one of these.
- **Privilege escalation guards:** `set_user_roles` calls `_assert_actor_can_grant` and refuses to remove the last admin.
- **Credentials:** bcrypt with a SHA-256 pre-hash (avoids bcrypt's 72-byte truncation), a dummy hash on unknown emails so response time does not reveal which emails exist, identical errors for every login failure and on register, refresh tokens rotated and stored hashed in an HttpOnly cookie, access-token `jti` revocation, and reset/invite/approval tokens that are hashed, expiring and single-use.
- **Injection:** all SQL goes through SQLAlchemy with bound parameters, and full-text search uses `websearch_to_tsquery`. There is no `eval`, `pickle`, `yaml.load`, or `shell=True` anywhere in `app/`. Celery accepts JSON only.
- **XML/XXE:** the template parser sets `resolve_entities=False, no_network=True, load_dtd=False`, and lxml 6 does not resolve external entities by default.
- **SSRF:** every outbound URL is built from settings, never from request data. The editor callback uses only the *path* of the URL it is given, appends it to `ONLYOFFICE_INTERNAL_URL`, and does not follow redirects.
- **Uploads:** an MIME allowlist (no HTML or SVG), magic-byte sniffing, a size cap, storage keys that cannot escape the storage root (`is_relative_to` check), downloads sent with `Content-Disposition: attachment`, and the API's own `CSP: default-src 'none'`.
- **Configuration:** `validate_runtime_settings` refuses to boot production with default secrets, mock integrations, `DISABLE_RBAC`, wildcard CORS or hosts, insecure cookies, or rate limiting off. OpenAPI docs and the debug router are hidden outside dev. Security headers are set on both the backend and the frontend.
- **Frontend XSS:** React escapes output. `react-markdown` runs without `rehype-raw`, and a test guards that. Every `dangerouslySetInnerHTML` is static CSS, static SVG paths, or the theme bootstrap script. Blob URLs are shown only in a PDF `<iframe>` or an `<img>`. The image optimiser is disabled (`images.unoptimized`).
- **Logging:** the audit chain cannot be edited and records authorization denials. Request logs record the route *template*, so share tokens in the path are not logged, and sensitive query keys are redacted. Sentry runs with `send_default_pii=False`.

---

## Findings in detail

### 1. Postgres and Redis published on every host interface: Critical (A05)

`deploy/docker-compose.prod.yml`:

```yaml
postgres:
  environment: { POSTGRES_USER: legal_clm, POSTGRES_PASSWORD: legal_clm }
  ports: ["5432:5432"]      # the comment above says "NOT published"
redis:
  command: ["redis-server", "--appendonly", "yes"]   # no requirepass
  ports: ["6379:6379"]
backend:  ports: ["8000:8000"]   # plain HTTP, bypasses nginx/TLS
frontend: ports: ["3000:3000"]
```

- Anyone who can reach the host gets **full database access** with the password `legal_clm`, which is also committed in this file (`DATABASE_URL`).
- **Redis has no password and is the Celery broker.** An attacker can queue any registered task, including paid AI jobs, wipe the rate-limit and lockout counters, and use Redis's well-known `CONFIG SET dir`/`MODULE LOAD` techniques to take over the host.
- Docker writes its own iptables rules, so **published ports bypass `ufw`/firewalld**. A host firewall does not protect these ports.
- Ports 8000 and 3000 also serve plain HTTP directly, skipping nginx's TLS.

**Fix:** remove the four `ports:` blocks, or bind them to `127.0.0.1:` (nginx on the same host only needs `127.0.0.1:8000` and `127.0.0.1:3000`). Move the Postgres password into `backend/.env` and add `--requirepass`/ACLs to Redis. Extend `validate_runtime_settings` so it refuses a DB URL containing `legal_clm:legal_clm` and a Redis URL with no password.

### 2. Next.js 15.5.25: High (A06)

`npm audit --omit=dev` shows 1 critical, 4 high and 1 moderate advisories in production dependencies. For `next` specifically:

| Advisory | Applies? |
|---|---|
| GHSA-2464-fhr4-w9xw: unauthenticated RCE in the Image Optimization API via SVG (critical) | **Not reachable.** `images: { unoptimized: true }` |
| GHSA-pc58-hwjq-p385: cross-client response injection/disclosure, self-hosted | **Yes.** This is a `next start` self-hosted deploy |
| GHSA-4jqv-mc3x-m676 / GHSA-mcj8-r9mp-w47p: SSG/ISR cache poisoning | Likely low (pages are client-rendered), but upgrade anyway |
| GHSA-p3m5-59mp-jv5r: Server Actions DoS | Low (no server actions found) |

**Fix:** upgrade `next` and `eslint-config-next` to the latest 15.5.x (the advisories cover ≤15.5.28), then run `npm audit fix` for `sharp`, `postcss`, `semver` and `source-map-js`.

### 3. pypdf 6.19.0 + Pillow 12.3.0: High (A06)

Contracts, counterparty revisions, notices and court orders are PDFs that come from **outside the company**, and pypdf parses them. pip-audit lists 18 pypdf advisories: infinite loops, memory exhaustion, and CVE-2026-113786, where a crafted PDF makes pypdf call *any* Pillow image decoder. Pillow is installed, and 12.3.0 has around 40 advisories, many of them heap overflows, use-after-free or double-free bugs. Put together, a malicious contract PDF can at minimum crash or hang a worker, and these memory bugs could be a route to code execution.

**Fix:** `pypdf>=6.21.4`, `Pillow>=13.0.0` in `pyproject.toml` and `requirements.lock`, then rebuild the image.

### 4. Rate limiting collapses behind the proxy: Medium (A05/A07)

The prod compose runs `uvicorn ... --host 0.0.0.0` without `--forwarded-allow-ips`. uvicorn only trusts `X-Forwarded-For` from `127.0.0.1`, but nginx reaches the container through the Docker bridge (`172.x`), so every unauthenticated request looks like it comes from one IP. `/auth/login` (10/min), password reset and share links then share **one global bucket**: a single attacker can lock everyone out of login. `deploy/backend.env.example` already notes that the nginx and systemd configs disagree about where the backend runs.

**Fix:** settle on one topology. For Docker, add `--proxy-headers --forwarded-allow-ips=<nginx/bridge IP>`, and then set `FORCE_HTTPS=true` so HSTS is sent.

### 5. No MFA or account lockout: Medium (A07)

Login is limited only to 10/min **per IP**. Credential stuffing from many IPs, or slow guessing against one account, is never stopped, and there is no MFA or SSO for a system that holds privileged legal documents. The only password rule is `min_length=10`.

**Fix:** add a per-account failure counter with backoff (Redis, keyed by user id), TOTP or SSO (OIDC/SAML) for at least admins and approvers, and optionally a breached-password check.

### 6. Frontend: no script CSP, token in localStorage: Medium (A05)

`next.config.mjs` sends only `frame-ancestors 'none'`. `CSP_TEMPLATE` exists but is turned off. The access token is stored in `localStorage` (`lib/api.ts`), so **any** XSS, including one from a compromised npm package, can steal a token that is valid for 60 minutes. I found no XSS today. This finding is about limiting the damage if one appears.

**Fix:** turn on the CSP template, ideally with per-request nonces through middleware rather than `'unsafe-inline'`, and keep the access token in memory only (the refresh cookie already brings it back after a reload).

### 7. Intake webhooks accept unauthenticated requests in non-"production" environments: Medium (A07)

`app/intake/ingest.py` `check_webhook_secret` and `verify_teams_hmac` refuse requests only when `settings.environment == "production"`. `validate_runtime_settings` also accepts `prod`, `staging` and `stage`, and with those values and no secret set, `/intake/email-webhook` and `/intake/teams-webhook` are **open**: anyone can file intake requests and trigger paid AI triage. The password-reset flag was already fixed for exactly this mistake (comment in `request_password_reset`).

**Fix:** refuse unless the environment is in `{"local","development","dev","test"}`, and add `INTAKE_WEBHOOK_SECRET` to the production config checks when the email channel is in use.

### 8. Gaps in the production config guard: Medium (A05)

`validate_runtime_settings` does not require:
- `FORCE_HTTPS=true`, so no HSTS is sent from the API (the frontend sends its own)
- `DEBUG=false`, so Starlette's traceback page can be turned on in production
- a non-default DB password or a Redis password (see #1)
- `ENABLE_CLAMAV` (see #11)

**Fix:** add these four checks, with a documented opt-out where there is a reason (for example TLS terminated somewhere else).

### 9. API keys never expire and have no scope: Low–Medium (A07)

`ApiKey` has no `expires_at` and no scope, so a key acts as the user with all of their permissions until someone revokes it by hand. These keys are used by the MCP server and agents.

**Fix:** add `expires_at` (required, with a default such as 90 days) and an optional permission subset that is intersected in `get_current_user`.

### 10. Data at rest: Low–Medium (A02)

`admin_setting` rows marked `is_secret` are hidden from the API but stored in **plaintext** in the database. The prod compose sets `ALLOW_LOCAL_STORAGE_IN_PRODUCTION=true`, so contract files are unencrypted files on a Docker volume. S3 (SSE-S3 is the default there) is fine.

**Fix:** either rely on full-disk or volume encryption on the VM and document that, or encrypt `is_secret` values with a key from the environment (Fernet).

### 11. No malware scanning by default: Low–Medium (A08/A04)

`_scan_for_malware` is a no-op unless `ENABLE_CLAMAV=true`, and the `clamd` client is not in the image (a TODO in `contract_files/service.py`). Counterparty files are later downloaded by staff and opened in Word.

**Fix:** add the ClamAV sidecar and `clamd` to the prod image, and require the flag in production.

### 12. External share links: Low (A07)

- Passcode lockout is keyed on `token + IP`, so guesses spread across many IPs are never locked out, and it stops working (allows requests) whenever Redis is unavailable.
- `expires_at` is optional, so a share link can live forever.

**Fix:** add a per-token failure count (any IP) that revokes the share after N failures, and require an expiry (default 30 days).

### 13. Tokens in URLs: Low (A09/A02)

`/approvals/review/{token}` and the editor `contract-file?token=` / `contract-saved?token=` put bearer credentials in URLs. The app's own logs redact them, but **nginx access logs do not**. Approval tokens are single-use, but the review link stays readable until it expires.

**Fix:** add a custom nginx `log_format` that drops `$request_uri` query strings for these locations, or move the token to a fragment or POST body.

### 14. Editor save checks read access, not edit access: Low (A01)

`contract_saved` calls `get_contract_for_user(...)` without `edit=True`. Taking advantage of this needs a save callback signed by ONLYOFFICE, and the editor itself opens read-only users in view mode, so the risk is small. Still, the server should enforce the edit right on its own.

**Fix:** use `get_contract_for_user(..., edit=True)`.

### 15. Zip bomb in `revisions.unmarked_view`: Low (A04)

The other `.docx` readers cap the uncompressed size at 200 MB. `unmarked_view` calls `z.read("word/document.xml")` with no limit. In practice the version upload runs through the guarded reader first, so this is defence in depth.

**Fix:** check `z.getinfo("word/document.xml").file_size` against the same cap.

### 16. Other dependency advisories: Low (A06)

- **Backend (pip-audit, 12 packages / 127 advisories):**
  - `pyjwt 2.13.0` (13): not exploitable as used here (a single `HS256`, no JWK/JWKS, revocation by `jti` rather than raw token). Upgrade to ≥2.15.0 anyway.
  - `urllib3 2.7.0` → 2.8.0
  - `certifi` → 2026.10.18 (distrusted root)
  - `anyio` → 4.14.2
  - `dnspython` → 2.9.2
  - `fsspec` → 2026.6.0
  - `filelock` → 4.3.0 (mostly Windows or shared-directory issues)
  - `langgraph-sdk` → 0.4.6
  - `setuptools` → 84.1.0
  - `orjson 3.12.0`: no fix released yet
- **Frontend:** `dompurify` (pulled in by `jspdf`, used only on the trademark PDF export), `postcss`, `sharp` and `source-map-js` are build-time or not reachable. `npm audit fix` clears them.

### 17. Supply chain hygiene: Low (A08)

- GitHub Actions are pinned to tags (`actions/checkout@v4`). Pin them to commit SHAs.
- `docx-preview` is still in `package.json` but nothing in `src/` imports it. Remove it.
- On the positive side, lockfiles are used (`npm ci`, `requirements.lock`) and both images run as a non-root `aegis` user.

### 18. Monitoring: Info (A09)

Logging is strong (see above). What is missing is **alerting**: nothing pages anyone on spikes in `auth.login_failed`, `access.denied`, webhook 401s or share passcode failures. `/client-logs` is unauthenticated by design (60/min, size-capped) and can be used to fill the logs with noise.

---

## Suggested order of work

1. **Today:** #1 (close ports and set DB/Redis passwords). This is a config-only change.
2. **This week:** #3 and #2 (dependency bumps), #7 (one-line environment check), #4 (proxy trust + `FORCE_HTTPS`).
3. **Next:** #5 (account lockout, then MFA/SSO), #6 (CSP + in-memory token), #8, #9.
4. **Backlog:** #10–#18.

## What was not covered

- No dynamic testing (DAST) or fuzzing, and no test against a deployed instance.
- AI-specific risks (prompt injection from contract text that steers assistant tools) belong to the OWASP **LLM** Top 10 and were not assessed here. The tool policy gate and the confirmation step for state-changing tools exist, but I did not test them adversarially.
- The `word-addin/` and the MCP server (`specs/007`) were not reviewed.
- Uncommitted work on this branch was included as it stands on disk.
