from api.models import Application


class BuildLimitExceeded(ValueError):
    pass


class DeploymentBuildBudgetMixin:
    def _build_concurrency_key(self, application: Application) -> str:
        return f"builds_concurrent:{application.infrastructure_id}"

    def _enforce_build_budgets(self, application: Application) -> None:
        from django.conf import settings
        from shared.errors.exception import HttpError
        from shared.ratelimit.budget import (
            acquire_concurrency_slot,
            customer_call_budget,
        )

        rate_limit = getattr(settings, 'PLATFORM_BUILD_MAX_PER_USER_PER_HOUR', 20)
        try:
            retry_after = customer_call_budget(application.user_id, 'builds_started', rate_limit, 3600)
        except HttpError as e:
            raise ValueError("Build rate limiter is unavailable — deploy not started") from e
        if retry_after is not None:
            raise BuildLimitExceeded(
                f"Build rate limit exceeded ({rate_limit} builds/hour for this user) — "
                f"try again in {retry_after}s"
            )

        concurrency_limit = getattr(settings, 'PLATFORM_BUILD_MAX_CONCURRENT_PER_INFRA', 2)
        build_timeout = getattr(settings, 'PLATFORM_BUILDER_BUILD_TIMEOUT_SECONDS', 1800)
        try:
            acquired = acquire_concurrency_slot(
                self._build_concurrency_key(application), concurrency_limit, build_timeout + 300,
            )
        except HttpError as e:
            raise ValueError("Build concurrency limiter is unavailable — deploy not started") from e
        if not acquired:
            raise BuildLimitExceeded(
                f"Too many concurrent builds for this infrastructure (max {concurrency_limit}) "
                "— try again shortly"
            )

    def _release_build_concurrency_slot(self, key: str) -> None:
        from shared.ratelimit.budget import release_concurrency_slot
        release_concurrency_slot(key)
