from django.conf import settings
from rest_framework import status
from rest_framework.response import Response
from shared.errors.failure_hints import explain_failure
from shared.kill_switch import PlatformPaused, require_running
from shared.ratelimit.quota import QuotaExceeded, QuotaRule, charge

QUOTA_SETTINGS = {
    ("deploy", "user"): ("DEPLOY_QUOTA_PER_USER_PER_HOUR", "deploys"),
    ("deploy", "org"): ("DEPLOY_QUOTA_PER_ORG_PER_HOUR", "deploys"),
    ("build", "user"): ("PLATFORM_BUILD_MAX_PER_USER_PER_HOUR", "builds"),
    ("build", "org"): ("PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR", "builds"),
}


def _rules(actions):
    return [
        QuotaRule(action=action, scope=scope, limit=getattr(settings, name), noun=noun)
        for (action, scope), (name, noun) in QUOTA_SETTINGS.items()
        if action in actions
    ]


def charge_deploy_quota(*, user_id, organization_id, builds: bool) -> None:
    require_running()
    actions = ("deploy", "build") if builds else ("deploy",)
    subjects = {"user": user_id, "org": organization_id}
    charge(_rules(actions), subjects)


def charge_preview_quota(*, application_id, organization_id) -> None:
    """A preview build counts as a build and a deploy for the organization, and against its own
    per-application hourly limit, charged first so a chatty repo hits that limit before it
    uses up the organization's quota for real deploys."""
    require_running()
    preview_rule = QuotaRule(
        action="preview", scope="app", limit=settings.PREVIEW_DEPLOYS_PER_APP_PER_HOUR, noun="preview deploys",
    )
    charge(
        [preview_rule, *_rules(("deploy", "build"))],
        {"app": application_id, "org": organization_id},
    )


def quota_exceeded_response(exc: QuotaExceeded | PlatformPaused) -> Response:
    if isinstance(exc, PlatformPaused):
        return Response(exc.as_response_body(), status=status.HTTP_503_SERVICE_UNAVAILABLE)
    body = {**exc.as_response_body(), "failure_hint": explain_failure(f"{exc.code} Retry-After", None, "quota")}
    return Response(
        body,
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        headers={"Retry-After": str(exc.retry_after)},
    )
