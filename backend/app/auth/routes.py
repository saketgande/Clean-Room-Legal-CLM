import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.auth.dependencies import get_auth_service
from app.auth.schemas import (
    AcceptInvitationRequest,
    ApiKeyCreate,
    ApiKeyResponse,
    ApprovalRequest,
    LoginRequest,
    LogoutRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    PasswordResetRequestResponse,
    RefreshTokenRequest,
    RegisterRequest,
    RegistrationResponse,
    RoleSwitchRequest,
    SetupAdminRequest,
    TokenResponse,
    UserInvitationCreate,
    UserInvitationResponse,
    UserResponse,
)
from app.auth.service import AuthService, as_user_response
from app.core.authz import record_decision
from app.core.config import settings
from app.core.deps import get_current_user, request_auth, require_permission
from app.core.rate_limit import limiter
from app.integrations.dependencies import get_resend_client
from app.integrations.resend import EmailSender

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    """Set the refresh token as an HttpOnly cookie scoped to /auth.

    Why a cookie: localStorage made the refresh token reachable from any
    XSS, which gave an attacker a 30-day persistent session. HttpOnly +
    SameSite + Secure removes JS access entirely.
    """
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=refresh_token,
        max_age=settings.refresh_token_expire_days * 24 * 3600,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,
        path=settings.refresh_cookie_path,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path=settings.refresh_cookie_path,
    )


def _emit_token_response(response: Response, payload: dict) -> dict:
    """Set the refresh cookie and optionally strip the refresh_token from the body."""
    refresh_token = payload.get("refresh_token")
    if refresh_token:
        _set_refresh_cookie(response, refresh_token)
    if not settings.expose_refresh_token_in_body:
        payload = {k: v for k, v in payload.items() if k != "refresh_token"}
    return payload


def _read_refresh_token(request: Request, body_value: str | None) -> str | None:
    """Prefer the HttpOnly cookie; fall back to the body for legacy clients."""
    cookie_token = request.cookies.get(settings.refresh_cookie_name)
    return cookie_token or body_value


@router.post("/setup/first-admin", response_model=UserResponse)
def setup_first_admin(
    payload: SetupAdminRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
):
    user = auth_service.create_first_admin(payload, request_id=getattr(request.state, "request_id", None))
    return as_user_response(user)


@router.post("/register", response_model=RegistrationResponse)
@limiter.limit(settings.rate_limit_login)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),
):
    # ``response`` is unused inside the handler, but slowapi's @limiter.limit
    # injects the rate-limit headers (X-RateLimit-*, Retry-After) into it —
    # the decorator raises if the parameter isn't there.
    _ = response
    status, _user = auth_service.register_user(payload)
    # Identical body for every outcome. The user is never echoed: returning it
    # for a new address but null for a collision let an unauthenticated caller
    # enumerate registered emails (and leaked the org_id to them).
    return {
        "status": status,
        "message": (
            "If the address is eligible, registration has been received and is "
            "pending administrator review."
        ),
        "user": None,
    }


@router.post("/login", response_model=TokenResponse)
@limiter.limit(settings.rate_limit_login)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),
):
    tokens = auth_service.login_user(
        str(payload.email),
        payload.password,
        request_id=getattr(request.state, "request_id", None),
    )
    return _emit_token_response(response, tokens)


@router.post("/refresh", response_model=TokenResponse)
@limiter.limit(settings.rate_limit_refresh)
def refresh(
    payload: RefreshTokenRequest,
    request: Request,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),
):
    refresh_token = _read_refresh_token(request, payload.refresh_token)
    tokens = auth_service.refresh_login_tokens(
        refresh_token=refresh_token,
        request_id=getattr(request.state, "request_id", None),
    )
    return _emit_token_response(response, tokens)


@router.post("/logout", status_code=204)
def logout(
    payload: LogoutRequest,
    request: Request,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(get_current_user),
):
    refresh_token = _read_refresh_token(request, payload.refresh_token)
    # Pull the access-token claims off request.state so we can revoke its jti.
    access_jti = getattr(request.state, "access_token_jti", None)
    access_exp = getattr(request.state, "access_token_exp", None)
    if isinstance(access_exp, int):
        access_exp = datetime.fromtimestamp(access_exp, tz=UTC)
    elif access_exp is None:
        # Fall back to the configured max so the revocation row outlives
        # any token signed with the current settings.
        access_exp = datetime.now(UTC) + timedelta(minutes=settings.access_token_expire_minutes)
    auth_service.revoke_refresh_token(
        user=current_user,
        refresh_token=refresh_token,
        access_token_jti=access_jti,
        access_token_exp=access_exp,
        request_id=getattr(request.state, "request_id", None),
    )
    try:
        from app.trademarks.reveal_store import purge_user

        purge_user(current_user.org_id, current_user.id)
    except Exception:
        logger.warning("could not purge trademark reveal stash on logout")
    _clear_refresh_cookie(response)


@router.post("/active-role", response_model=UserResponse)
def active_role(
    payload: RoleSwitchRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(get_current_user),
):
    user = auth_service.switch_active_role(
        actor=current_user,
        role_id=payload.role_id,
        role_name=payload.role_name,
        request_id=getattr(request.state, "request_id", None),
    )
    return as_user_response(user)


@router.post("/invitations/accept", response_model=TokenResponse)
@limiter.limit(settings.rate_limit_invitation_accept)
def accept_invitation(
    payload: AcceptInvitationRequest,
    request: Request,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),
):
    tokens = auth_service.accept_user_invitation(
        payload=payload,
        request_id=getattr(request.state, "request_id", None),
    )
    return _emit_token_response(response, tokens)


@router.post("/password-reset/request", response_model=PasswordResetRequestResponse)
@limiter.limit(settings.rate_limit_password_reset)
def password_reset_request(
    payload: PasswordResetRequest,
    request: Request,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),
):
    return auth_service.request_password_reset(
        email=str(payload.email),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/password-reset/confirm", status_code=204)
@limiter.limit(settings.rate_limit_password_reset)
def password_reset_confirm(
    payload: PasswordResetConfirmRequest,
    request: Request,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service),
):
    auth_service.confirm_password_reset(
        payload=payload,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/me", response_model=UserResponse)
def me(current_user=Depends(get_current_user)):
    return as_user_response(current_user)


@users_router.get("", response_model=list[UserResponse])
def list_users(
    status: str | None = None,
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(require_permission("user:approve")),
):
    """List org users, optionally filtered by status.

    Surfaces the ``pending_approval`` queue to the admin UI; the existing
    ``/users/join-requests`` route only returns the domain-rejected join
    requests, leaving in-domain self-registrations invisible.
    """
    return auth_service.list_org_users(actor=current_user, status_filter=status)


@users_router.post("/{user_id}/approval", response_model=UserResponse)
def decide_approval(
    user_id: str,
    payload: ApprovalRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(require_permission("user:approve")),
):
    user = auth_service.decide_user_approval(
        target_user_id=user_id,
        decision=payload.decision,
        role_name=payload.role_name,
        reason=payload.reason,
        actor=current_user,
        request_id=getattr(request.state, "request_id", None),
    )
    return as_user_response(user)


@users_router.get("/invitations", response_model=list[UserInvitationResponse])
def invitations(
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(require_permission("user:approve")),
):
    return auth_service.list_user_invitations(actor=current_user)


async def _send_invitation_email(
    *,
    email: str,
    token: str | None,
    role_name: str,
    inviter_name: str,
    email_sender: EmailSender,
) -> bool:
    """Email the invitee an accept link. Best-effort: returns True on delivery,
    False otherwise.

    A delivery failure (Resend not configured, transient upstream error) must
    NEVER fail the invitation — the token is still returned in the response so
    the admin can copy the link from the UI and share it manually.
    """
    if not token:
        return False
    accept_url = f"{settings.app_base_url.rstrip('/')}/invitations/accept?token={token}"
    try:
        await email_sender.send_email(
            to=email,
            subject="You've been invited to AEGIS",
            html=(
                '<div style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:480px">'
                f'<p style="font-size:15px;color:#0f172a"><b>{inviter_name}</b> invited you to '
                f'join their organization on <b>AEGIS</b> as <b>{role_name}</b>.</p>'
                '<p style="margin:24px 0">'
                f'<a href="{accept_url}" style="display:inline-block;background:#7c3aed;'
                'color:#fff;padding:11px 22px;border-radius:8px;text-decoration:none;'
                'font-weight:600">Accept invitation</a></p>'
                '<p style="font-size:12px;color:#64748b">Or paste this link into your browser:<br>'
                f'<a href="{accept_url}" style="color:#7c3aed">{accept_url}</a></p>'
                '<p style="font-size:12px;color:#64748b">If you weren\'t expecting this, '
                'you can ignore this email.</p></div>'
            ),
        )
        return True
    except Exception:
        logger.exception("invitation email delivery failed")
        return False


@users_router.post(
    "/invitations",
    response_model=UserInvitationResponse,
    status_code=201,
)
async def create_invitation(
    payload: UserInvitationCreate,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    email_sender: EmailSender = Depends(get_resend_client),
    current_user=Depends(require_permission("user:approve")),
):
    result = auth_service.create_user_invitation(
        payload=payload,
        actor=current_user,
        request_id=getattr(request.state, "request_id", None),
    )
    # Fire the invite email (best-effort) and tell the UI whether it landed, so
    # it can prompt the admin to share the copyable link when email is off.
    result["email_sent"] = await _send_invitation_email(
        email=result["email"],
        token=result.get("token"),
        role_name=result["role_name"],
        inviter_name=getattr(current_user, "full_name", None) or "A colleague",
        email_sender=email_sender,
    )
    return result


@users_router.post("/invitations/{invitation_id}/revoke", response_model=UserInvitationResponse)
def revoke_invitation(
    invitation_id: str,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(require_permission("user:approve")),
):
    return auth_service.revoke_user_invitation(
        invitation_id=invitation_id,
        actor=current_user,
        request_id=getattr(request.state, "request_id", None),
    )


@users_router.get("/api-keys", response_model=list[ApiKeyResponse])
def api_keys(
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(get_current_user),
):
    return auth_service.list_api_keys(actor=current_user)


@users_router.post("/api-keys", response_model=ApiKeyResponse, status_code=201)
def create_key(
    payload: ApiKeyCreate,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(get_current_user),
):
    auth = request_auth(request)
    if auth.method == "api_key":
        # A leaked key must not mint a replacement that outlives its own revocation.
        record_decision(
            user=current_user,
            action="api_key:create",
            outcome="denied",
            reason="api_key_auth",
        )
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "API keys can't create API keys — sign in to Aegis to create one",
        )
    return auth_service.create_api_key(
        payload=payload,
        actor=current_user,
        request_id=getattr(request.state, "request_id", None),
        auth_method=auth.method,
    )


@users_router.get("/{user_id}/api-keys", response_model=list[ApiKeyResponse])
def api_keys_for_user(
    user_id: str,
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(require_permission("user:approve")),
):
    return auth_service.list_api_keys_for_user(actor=current_user, user_id=user_id)


@users_router.post("/api-keys/{api_key_id}/revoke", response_model=ApiKeyResponse)
def revoke_key(
    api_key_id: str,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),
    current_user=Depends(get_current_user),
):
    return auth_service.revoke_api_key(
        api_key_id=api_key_id,
        actor=current_user,
        request_id=getattr(request.state, "request_id", None),
    )
