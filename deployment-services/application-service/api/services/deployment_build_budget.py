from api.models import Application


class BuildLimitExceeded(ValueError):
    pass


class DeploymentBuildBudgetMixin:
    def _build_concurrency_key(self, application: Application) -> str:
        return f"builds_concurrent:{application.infrastructure_id}"

    def _enforce_build_budgets(self, application: Application) -> None:
        from django.conf import settings
        from shared.errors.exception import HttpError
        from shared.ratelimit.budget import acquire_concurrency_slot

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
