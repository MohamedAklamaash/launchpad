from fastapi import APIRouter

from app.api.endpoints import (
    api_token,
    application,
    auth,
    custom_domain,
    database,
    infrastructure,
    notification,
    oidc,
    organization,
    payment,
    user,
)

api_router = APIRouter()

api_router.include_router(api_token.router)
api_router.include_router(auth.router)
api_router.include_router(auth.user_router)
api_router.include_router(organization.router)
api_router.include_router(organization.invitation_router)
api_router.include_router(user.router)
api_router.include_router(notification.router)
api_router.include_router(infrastructure.router)
api_router.include_router(application.build_router)
api_router.include_router(infrastructure.aws_router)
api_router.include_router(payment.router)
api_router.include_router(application.router)
api_router.include_router(application.webhook_router)
api_router.include_router(database.router)
api_router.include_router(custom_domain.router)
api_router.include_router(oidc.router)
