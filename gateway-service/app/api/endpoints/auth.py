from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.core.config import settings
from app.services.proxy import proxy_request

router = APIRouter(prefix="/auth", tags=["Auth"])
user_router = APIRouter(prefix="/user", tags=["GitHub OAuth"])

class RegisterBody(BaseModel):
    email: str = Field(example="user@example.com")
    password: str = Field(min_length=6, example="secret123")
    user_name: str = Field(min_length=3, example="johndoe")
    infra_id: str = Field(example="018e1234-abcd-7000-8000-000000000001")
    role: str = Field(example="USER", description="ADMIN or USER")

class LoginBody(BaseModel):
    email: str = Field(example="user@example.com")
    password: str = Field(min_length=6, example="secret123")

class AuthTokens(BaseModel):
    accessToken: str
    refreshToken: str

class ForgotPasswordBody(BaseModel):
    email: str = Field(example="user@example.com")

class ForgotPasswordResponse(BaseModel):
    message: str = Field(
        example="If that email is registered, a verification code has been sent to it.",
        description="Identical for a known or unknown email — never reveals account "
                    "existence, and never contains the code itself.",
    )

class AuthenticateOtpBody(BaseModel):
    email: str = Field(example="user@example.com")
    otp: str = Field(min_length=6, max_length=6, example="123456")
    new_password: str | None = Field(
        default=None, min_length=6, max_length=72,
        description="Password to set on first verification of an invited account. The "
                    "inviter-chosen password never survives first verification.",
    )

class VerifyResetOTPBody(BaseModel):
    email: str = Field(example="user@example.com")
    otp: str = Field(min_length=6, max_length=6, example="482910")

class ResetPasswordBody(BaseModel):
    token: str = Field(example="eyJhbGciOiJIUzI1NiJ9...")
    newPassword: str = Field(min_length=6, example="newSecret123")

class UpdatePasswordBody(BaseModel):
    oldPassword: str = Field(min_length=6, example="oldSecret123")
    newPassword: str = Field(min_length=6, example="newSecret456")

class RefreshBody(BaseModel):
    token: str = Field(example="eyJhbGciOiJIUzI1NiJ9...")

class SwitchOrgBody(BaseModel):
    organization_id: UUID
    refresh_token: str = Field(example="eyJhbGciOiJIUzI1NiJ9...")

class RevokeBody(BaseModel):
    refreshToken: str | None = Field(default=None, example="eyJhbGciOiJIUzI1NiJ9...")

class SuccessResponse(BaseModel):
    success: bool

class GitHubUser(BaseModel):
    id: str
    email: str
    user_name: str
    profile_url: str | None = None
    accessToken: str
    refreshToken: str


@router.post("/register", summary="Register an invited user",
             response_model=AuthTokens, status_code=201)
async def auth_register(body: RegisterBody, request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/register", request)


@router.get("/invited-users", summary="List users the caller has invited (with verification status)")
async def auth_list_invited_users(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/invited-users", request)


@router.delete("/invited-users/{user_id}", summary="Remove a member from the org (deletes account only if last org)")
async def auth_remove_member(user_id: UUID, request: Request):
    """`user_id` is an `InvitedUser.id` (auth-service), a UUID primary key — not
    user-service's `User.user_id`, which is an untyped string column (see user.py)."""
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/auth/invited-users/{user_id}", request)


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
             response_model=SuccessResponse)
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


@user_router.get("/me", summary="Get current authenticated user", response_model=GitHubUser)
async def user_me(request: Request):
    return await proxy_request(f"{settings.AUTH_SERVICE_URL}/api/v1/user/me", request)
