from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Path, Request
from fastapi.responses import RedirectResponse

from app.core.config import settings
from app.schemas.auth import (
    AuthenticateOtpBody,
    AuthTokens,
    ForgotPasswordBody,
    ForgotPasswordResponse,
    GitHubUser,
    LoginBody,
    RefreshBody,
    RegisterBody,
    ResetPasswordBody,
    RevokeBody,
    SignInMethods,
    SignupBody,
    SignupResponse,
    SuccessResponse,
    SwitchOrgBody,
    UpdatePasswordBody,
    VerifyResetOTPBody,
    VerifyResetOTPResponse,
)
from app.services.proxy import proxy_request

OAuthProviderId = Annotated[str, Path(pattern=r"^[a-z][a-z0-9_]{1,31}$", description="Sign-in provider id from GET /auth/methods")]

router = APIRouter(prefix="/auth", tags=["Auth"])
user_router = APIRouter(prefix="/user", tags=["GitHub OAuth"])


@router.post("/register", summary="Register an invited user",
             response_model=AuthTokens, status_code=201)
async def auth_register(body: RegisterBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/register", request)


@router.get("/invited-users", summary="List users the caller has invited (with verification status)")
async def auth_list_invited_users(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/invited-users", request)


@router.delete("/invited-users/{user_id}", summary="Remove a member from the org (deletes account only if last org)")
async def auth_remove_member(user_id: UUID, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/invited-users/{user_id}", request)


@router.get("/methods", summary="Which sign-in methods this deployment offers",
            response_model=SignInMethods)
async def auth_methods(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/methods", request)


@router.post("/signup", summary="Start an email sign-up", response_model=SignupResponse,
             status_code=202,
             description="Always 202 with the same body, whether or not the address already "
                         "has an account. The password is chosen when the emailed code is "
                         "verified through `POST /auth/authenticate-with-otp`.")
async def auth_signup(body: SignupBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/signup", request)


@router.post("/login", summary="Login with email and password", response_model=AuthTokens)
async def auth_login(body: LoginBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/login", request)


@router.get("/authenticate-with-otp", summary="Verify email OTP after registration (magic-link form)",
            response_model=AuthTokens,
            description="Query params: `email` and `otp`. Only the verification email's "
                        "own link should use this — prefer POST for anything else, since "
                        "a GET puts the OTP in the URL (access logs, browser history).")
async def auth_otp(email: str, otp: str, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/authenticate-with-otp", request)


@router.post("/authenticate-with-otp", summary="Verify email OTP after registration",
             response_model=AuthTokens)
async def auth_otp_body(body: AuthenticateOtpBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/authenticate-with-otp", request)


@router.post("/forgot-password", summary="Request a password reset code",
             response_model=ForgotPasswordResponse, status_code=202)
async def auth_forgot_password(body: ForgotPasswordBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/forgot-password", request)


@router.post("/verify-reset-otp", summary="Verify password reset OTP",
             response_model=VerifyResetOTPResponse)
async def auth_verify_reset_otp(body: VerifyResetOTPBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/verify-reset-otp", request)


@router.post("/reset-password", summary="Reset password using reset token",
             response_model=SuccessResponse)
async def auth_reset_password(body: ResetPasswordBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/reset-password", request)


@router.post("/update-password", summary="Update password (authenticated)",
             response_model=SuccessResponse)
async def auth_update_password(body: UpdatePasswordBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/update-password", request)


@router.post("/refresh", summary="Refresh access token", response_model=AuthTokens)
async def auth_refresh(body: RefreshBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/refresh", request)


@router.post("/revoke", summary="Revoke all of the caller's own refresh tokens", status_code=204)
async def auth_revoke(body: RevokeBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/revoke", request)


@router.post("/switch-org", summary="Switch the caller's active organization scope",
             response_model=AuthTokens,
             description="Behind ORGS_ENABLED (auth-service). Requires both a valid "
                         "Authorization bearer token and the caller's current "
                         "refresh_token in the body; non-members and removed members "
                         "both get a 404.")
async def auth_switch_org(body: SwitchOrgBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/switch-org", request)


@router.get("/github", summary="Initiate GitHub OAuth login",
            description="Redirects to GitHub authorization page. No body or params required.",
            status_code=302)
async def auth_github(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/login", request)


@user_router.get("/login", summary="Initiate GitHub OAuth login",
                 description="Redirects to GitHub authorization page.", status_code=302)
async def user_github_login(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/login", request)


@user_router.get("/callback", summary="GitHub OAuth callback",
                 description="GitHub redirects here with `code` query param. Exchanges it for tokens and redirects to the frontend with `access_token` and `refresh_token` in the URL fragment. When GitHub sends `error` (e.g. the user clicked Cancel) or no `code`, redirects to the frontend login page with `?error=`.",
                 status_code=302)
async def user_github_callback(request: Request, code: str | None = None, error: str | None = None):
    if error or not code:
        return RedirectResponse(
            f"{settings.FRONTEND_URL.rstrip('/')}/login?error={quote(error or 'access_denied')}",
            status_code=302,
        )
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/callback", request)


@user_router.get("/google/login", summary="Initiate Google sign-in",
                 description="Redirects to Google's authorization page (OpenID Connect, PKCE).",
                 status_code=302)
async def user_google_login(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/google/login", request)


@user_router.get("/google/callback", summary="Google sign-in callback",
                 description="Google redirects here with `code` and `state`. Redirects to the "
                             "frontend with tokens in the URL fragment, or to `/login?error=`.",
                 status_code=302)
async def user_google_callback(request: Request, code: str | None = None, error: str | None = None):
    if error or not code:
        return RedirectResponse(
            f"{settings.FRONTEND_URL.rstrip('/')}/login?error={quote(error or 'access_denied')}",
            status_code=302,
        )
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/google/callback", request)


@user_router.post("/github/link", summary="Start connecting GitHub to the signed-in account",
                  description="Session JWT only. Returns `{url}`: open it in the browser to continue to GitHub.")
async def user_github_link_start(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/github/link", request)


@user_router.delete("/github/link", summary="Forget the stored GitHub token for the signed-in account",
                    status_code=204)
async def user_github_link_delete(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/github/link", request)


@user_router.get("/github/link/start", summary="Browser hop that sets the link state cookie",
                 description="Reached through the `url` that `POST /user/github/link` returns; redirects to GitHub.",
                 status_code=302)
async def user_github_link_redirect(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/github/link/start", request)


@user_router.get("/callback/link", summary="GitHub callback for connecting GitHub to a signed-in account",
                 description="A path under the registered GitHub callback. Redirects to the dashboard "
                             "settings page with `?github=linked` or `?github_error=`.",
                 status_code=302)
async def user_github_link_callback(request: Request, code: str | None = None, error: str | None = None):
    if error or not code:
        return RedirectResponse(
            f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/settings?github_error={quote(error or 'access_denied')}",
            status_code=302,
        )
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/callback/link", request)


@user_router.get("/oauth/{provider}/login", summary="Initiate sign-in with GitLab or Bitbucket",
                 description="Redirects to the provider's authorization page. `provider` is an id from `GET /auth/methods`.",
                 status_code=302)
async def user_oauth_login(provider: OAuthProviderId, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/oauth/{quote(provider, safe='')}/login", request)


@user_router.get("/oauth/{provider}/callback", summary="GitLab or Bitbucket callback",
                 description="One redirect URI for sign-in and for connecting a signed-in account. Redirects to the "
                             "frontend with tokens in the URL fragment, to `/login?error=`, or to the settings page.",
                 status_code=302)
async def user_oauth_callback(provider: OAuthProviderId, request: Request, code: str | None = None, error: str | None = None):
    if error or not code:
        return RedirectResponse(
            f"{settings.FRONTEND_URL.rstrip('/')}/login?error={quote(error or 'access_denied')}",
            status_code=302,
        )
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/oauth/{quote(provider, safe='')}/callback", request)


@user_router.post("/oauth/{provider}/link", summary="Start connecting GitLab or Bitbucket to the signed-in account",
                  description="Session JWT only. Returns `{url}`: open it in the browser to continue to the provider.")
async def user_oauth_link_start(provider: OAuthProviderId, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/oauth/{quote(provider, safe='')}/link", request)


@user_router.get("/oauth/{provider}/link/start", summary="Browser hop that sets the link state cookie",
                 description="Reached through the `url` that the link start returns; redirects to the provider.",
                 status_code=302)
async def user_oauth_link_redirect(provider: OAuthProviderId, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/oauth/{quote(provider, safe='')}/link/start", request)


@user_router.get("/me", summary="Get current authenticated user", response_model=GitHubUser)
async def user_me(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/me", request)
