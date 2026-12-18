"""Tests for the post-review security hardening pass.

Each test maps to one or more findings in CODE_REVIEW_2026-05-19.md.
"""

from __future__ import annotations

import pytest

from app.contract_files.service import _sniff_mime_type
from app.core.config import Settings, validate_runtime_settings
from app.core.sanitize import (
    REDACTED,
    parse_sensitive_keys,
    redact_query_string,
)
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

# --- bcrypt pre-hashing (#11) ---------------------------------------------


def test_long_passwords_with_different_suffixes_hash_differently():
    """bcrypt silently truncates to 72 bytes. Without SHA-256 pre-hashing,
    two passwords that share the first 72 bytes hash identically.
    """
    base = "a" * 72
    h1 = hash_password(base + "tail-one")
    assert verify_password(base + "tail-one", h1)
    # Same first 72 bytes, different tail — must NOT verify against h1.
    assert not verify_password(base + "tail-TWO", h1)


# --- JWT revocation infra (#4) -------------------------------------------


def test_create_access_token_returns_payload_with_jti():
    token, payload = create_access_token("user-1", {"org_id": "org-1"})
    decoded = decode_access_token(token)
    assert payload["jti"] == decoded["jti"]
    assert payload["sub"] == "user-1"
    assert "iat" in payload


def test_decode_access_token_requires_jti():
    """A token without a jti must be rejected — we use jti for revocation."""
    from datetime import UTC, datetime, timedelta

    import jwt

    from app.core.config import settings as live_settings

    forged = jwt.encode(
        {
            "sub": "user-1",
            "typ": "access",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        live_settings.secret_key,
        algorithm="HS256",
    )
    with pytest.raises(ValueError):
        decode_access_token(forged)


# --- MIME spoofing protection (#6) ---------------------------------------


def test_mime_sniff_accepts_real_pdf():
    real_pdf = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>endobj"
    assert _sniff_mime_type(real_pdf, "application/pdf") == "application/pdf"


def test_mime_sniff_rejects_fake_pdf():
    """A client claiming application/pdf with non-PDF bytes must 415."""
    from fastapi import HTTPException

    fake = b"Not actually a PDF, just a string"
    with pytest.raises(HTTPException) as exc_info:
        _sniff_mime_type(fake, "application/pdf")
    assert exc_info.value.status_code == 415


def test_mime_sniff_passes_through_text_plain():
    """text/* has no magic — accept the claim."""
    assert _sniff_mime_type(b"hello world", "text/plain") == "text/plain"


def test_mime_sniff_rejects_binary_claimed_as_text_plain():
    """An executable declared text/plain was accepted because text/* skipped
    sniffing entirely, so arbitrary binaries landed in contract storage."""
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        _sniff_mime_type(b"MZ\x90\x00\x03\x00\x00\x00fake-exe", "text/plain")
    assert exc_info.value.status_code == 415


# --- Query-string redaction (#14) ----------------------------------------


def test_redact_passes_through_safe_query():
    out = redact_query_string("page=2&size=50", sensitive_keys=parse_sensitive_keys("token,passcode"))
    assert out == "page=2&size=50"


def test_redact_replaces_sensitive_keys():
    sensitive = parse_sensitive_keys("token,passcode")
    out = redact_query_string("token=abc123&page=2", sensitive_keys=sensitive)
    assert "abc123" not in (out or "")
    assert REDACTED in (out or "")


def test_redact_handles_opaque_query():
    out = redact_query_string("abc&def", sensitive_keys=set())
    assert out == REDACTED


# --- Production config gates (#10, refresh cookie) -----------------------


def test_runtime_settings_reject_password_reset_token_exposure_in_prod():
    settings = Settings(
        environment="production",
        secret_key="x" * 40,
        setup_token="y" * 32,
        mock_claude=False,
        mock_guardrails=False,
        guardrails_fail_closed=True,
        mock_docusign=False,
        mock_reducto=False,
        mock_resend=False,
        cors_origins="https://app.example.com",
        allowed_hosts="app.example.com",
        refresh_cookie_secure=True,
        expose_refresh_token_in_body=False,
        expose_password_reset_token_in_response=True,
    )
    with pytest.raises(RuntimeError) as exc:
        validate_runtime_settings(settings)
    assert "EXPOSE_PASSWORD_RESET_TOKEN_IN_RESPONSE" in str(exc.value)


def test_runtime_settings_accepts_a_correctly_locked_down_production_config():
    settings = Settings(
        environment="production",
        secret_key="x" * 40,
        setup_token="y" * 32,
        mock_claude=False,
        mock_guardrails=False,
        guardrails_fail_closed=True,
        mock_docusign=False,
        mock_reducto=False,
        mock_resend=False,
        mock_sendgrid=False,
        mock_signa=False,
        mock_tmsearch=False,
        mock_serper=False,
        trademark_web_masking_enabled=True,
        # Gate stays at its default (off) so no key is needed; conftest's env must not leak in.
        mock_ecourts=False,
        court_sync_enabled=False,
        # DocuSign Connect HMAC is required once DocuSign is live (mock off),
        # and public links must use a non-loopback https base URL.
        docusign_connect_hmac_key="z" * 40,
        resend_api_key="re_test_key",
        resend_from_email="legal@clm.acme.test",
        app_base_url="https://app.example.com",
        cors_origins="https://app.example.com",
        allowed_hosts="app.example.com",
        refresh_cookie_secure=True,
        refresh_cookie_samesite="strict",
        expose_refresh_token_in_body=False,
        expose_password_reset_token_in_response=False,
        storage_backend="s3",
        s3_bucket="clm-contracts",
        rate_limit_enabled=True,
        rate_limit_intake_create="10/minute;100/hour",
        rate_limit_intake_read="120/minute;3000/hour",
        rate_limit_intake_document="30/minute;300/hour",
    )
    # Must not raise.
    validate_runtime_settings(settings)
    # Guards owners hearing nothing: with no key every reminder send raises, and Resend refuses the
    # example.com sender, while the sweep still reports success.
    for bad in ({"resend_api_key": None}, {"resend_from_email": "legal-clm@example.com"}):
        with pytest.raises(RuntimeError, match="RESEND_"):
            validate_runtime_settings(settings.model_copy(update=bad))


@pytest.mark.parametrize("environment", ["local", "production"])
def test_a_token_ceiling_below_a_skills_budget_refuses_to_boot(environment):
    """Guards the env template's old CLAUDE_MAX_TOKENS_CEILING=8000: every skill budgeted above it was
    cut off, a cut-off answer stores nothing, and the contract went Active with no obligations."""
    from app.ai.gateway.features import feature_registry

    biggest = max(f.max_tokens for f in feature_registry.all())
    with pytest.raises(RuntimeError, match="CLAUDE_MAX_TOKENS_CEILING"):
        validate_runtime_settings(Settings(environment=environment, claude_max_tokens_ceiling=biggest - 1))
    validate_runtime_settings(Settings(environment="local", claude_max_tokens_ceiling=biggest))
    validate_runtime_settings(Settings(environment="local", claude_max_tokens_ceiling=0))


def _prod_settings(**overrides) -> Settings:
    base = dict(
        environment="production",
        secret_key="x" * 40,
        setup_token="y" * 32,
        mock_claude=False,
        mock_guardrails=False,
        guardrails_fail_closed=True,
        mock_docusign=False,
        mock_reducto=False,
        mock_resend=False,
        mock_sendgrid=False,
        mock_signa=False,
        mock_tmsearch=False,
        mock_serper=False,
        mock_ecourts=False,
        court_sync_enabled=False,
        docusign_connect_hmac_key="z" * 40,
        app_base_url="https://app.example.com",
        cors_origins="https://app.example.com",
        allowed_hosts="app.example.com",
        refresh_cookie_secure=True,
        refresh_cookie_samesite="strict",
        expose_refresh_token_in_body=False,
        expose_password_reset_token_in_response=False,
        storage_backend="s3",
        s3_bucket="clm-contracts",
    )
    base.update(overrides)
    return Settings(**base)


def test_runtime_settings_reject_rate_limiting_disabled_in_prod():
    """With RATE_LIMIT_ENABLED off the agent intake limits are silently void."""
    with pytest.raises(RuntimeError) as exc:
        validate_runtime_settings(_prod_settings(rate_limit_enabled=False))
    assert "RATE_LIMIT_ENABLED" in str(exc.value)


def test_runtime_settings_reject_unparseable_intake_limit_in_prod():
    """The limiter swallows errors, so a typo'd limit string would fail open."""
    with pytest.raises(RuntimeError) as exc:
        validate_runtime_settings(_prod_settings(rate_limit_intake_create="ten per minute"))
    assert "RATE_LIMIT_INTAKE_CREATE" in str(exc.value)


def test_court_sync_on_without_a_key_refused_in_production():
    """Gate on with no key would fail every provider call and block the provider on auth."""
    # CI has no .env, so the passing config names its own email sender.
    mail = dict(resend_api_key="re_test_key", resend_from_email="legal@clm.acme.test")
    with pytest.raises(RuntimeError, match="ECOURTS_API_KEY"):
        validate_runtime_settings(_prod_settings(court_sync_enabled=True, ecourts_api_key=None, **mail))
    validate_runtime_settings(_prod_settings(court_sync_enabled=True, ecourts_api_key="k", **mail))


def test_trademark_web_masking_off_refused_in_production_but_fine_in_dev():
    mail = dict(resend_api_key="re_test_key", resend_from_email="legal@clm.acme.test")
    with pytest.raises(RuntimeError, match="TRADEMARK_WEB_MASKING_ENABLED"):
        validate_runtime_settings(_prod_settings(trademark_web_masking_enabled=False, **mail))
    validate_runtime_settings(_prod_settings(trademark_web_masking_enabled=True, **mail))
    validate_runtime_settings(Settings(environment="local", trademark_web_masking_enabled=False))


def test_non_https_ecourts_base_url_refused_in_production():
    with pytest.raises(RuntimeError, match="ECOURTS_BASE_URL"):
        validate_runtime_settings(_prod_settings(ecourts_base_url="http://x.test/api/"))
    with pytest.raises(RuntimeError, match="MOCK_ECOURTS"):
        validate_runtime_settings(_prod_settings(mock_ecourts=True))
