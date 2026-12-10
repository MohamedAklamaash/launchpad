import logging

from django.conf import settings

logger = logging.getLogger(__name__)


class ExitStatusLookupError(Exception):
    pass


def fetch_remote_exit_status(infrastructure_id) -> str | None:
    from shared.resilience.http_client import ResilientHttpClient

    client = ResilientHttpClient(
        name="InfrastructureServiceExitStatusClient",
        base_url=settings.INFRASTRUCTURE_SERVICE_URL, timeout=5,
    )
    try:
        response = client.get(
            "/api/v1/internal/infrastructures/exit-status/",
            params={"infrastructure_id": str(infrastructure_id)},
            headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN},
            timeout=(2, 5),
        )
    except Exception as exc:
        raise ExitStatusLookupError(f"infrastructure-service unreachable: {exc}") from exc

    if response.status_code != 200:
        raise ExitStatusLookupError(f"infrastructure-service returned HTTP {response.status_code}")

    try:
        return response.json().get("exited_at")
    except Exception as exc:
        raise ExitStatusLookupError(f"malformed response body: {exc}") from exc
