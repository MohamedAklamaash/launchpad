from uuid import UUID

from pydantic import BaseModel, Field


class RegisterBody(BaseModel):
    email: str = Field(example="user@example.com")
    password: str = Field(min_length=6, example="secret123")
    user_name: str = Field(min_length=3, example="johndoe")
    infra_id: str = Field(example="018e1234-abcd-7000-8000-000000000001")
    role: str = Field(example="USER", description="ADMIN or USER")


class LoginBody(BaseModel):
    email: str = Field(example="user@example.com")
    password: str = Field(min_length=6, example="secret123")


class SignupBody(BaseModel):
    email: str = Field(example="user@example.com")
    user_name: str = Field(min_length=2, example="Jane Doe")


class SignupResponse(BaseModel):
    message: str = Field(
        example="If this address can be used, a 6-digit code has been sent to it.",
        description="Identical for a new or an already registered address.",
    )


class SignInMethod(BaseModel):
    id: str
    label: str
    login_path: str


class SignInMethods(BaseModel):
    github: bool
    google: bool
    email_signup: bool
    methods: list[SignInMethod] = []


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


class VerifyResetOTPResponse(BaseModel):
    success: bool
    token: str = Field(description="Short-lived token to send to /auth/reset-password.")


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
