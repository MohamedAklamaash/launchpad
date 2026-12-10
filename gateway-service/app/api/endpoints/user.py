from fastapi import APIRouter, Path, Request
from pydantic import BaseModel

from app.core.config import settings
from app.services.proxy import proxy_request

router = APIRouter(prefix="/users", tags=["Users"])

USER_ID_PATTERN = r"^[A-Za-z0-9_-]{1,128}$"


class UserResponse(BaseModel):
    user_id: str
    user_name: str
    email: str
    role: str
    profile_url: str | None = None
    infra_id: list[str] = []
    invited_by: str | None = None
    created_at: str
    updated_at: str


class UserSearchResult(BaseModel):
    user_id: str
    user_name: str
    email: str
    profile_url: str | None = None


@router.get("/", summary="Search users by username or email, scoped to the caller's own infras",
            response_model=list[UserSearchResult])
async def user_search(q: str, request: Request):
    return await proxy_request(f"{settings.USER_SERVICE_URL}/api/v1/users/", request)


@router.get("/{user_id}", summary="Get a user by ID — the caller may only fetch their own record",
            response_model=UserResponse)
async def user_get(user_id: str = Path(pattern=USER_ID_PATTERN), *, request: Request):
    return await proxy_request(f"{settings.USER_SERVICE_URL}/api/v1/users/{user_id}", request)
