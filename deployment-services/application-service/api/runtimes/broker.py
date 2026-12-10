"""Runs one allowlisted serverless-container operation through infrastructure-service
(POST internal/infrastructures/runtime-operation/), which alone holds the provider credential."""
from django.conf import settings

PATH = "/api/v1/internal/infrastructures/runtime-operation/"


class RuntimeBrokerError(Exception):
    pass


def run_operation(infrastructure_id, operation: str, params: dict) -> dict:
    from shared.resilience.http_client import ResilientHttpClient

    client = ResilientHttpClient(
        name="InfrastructureServiceRuntimeOperationClient", base_url=settings.INFRASTRUCTURE_SERVICE_URL, timeout=30,
    )
    try:
        response = client.post(
            PATH, json={"infrastructure_id": str(infrastructure_id), "operation": operation, "params": params},
            headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN}, timeout=(2, 1200),
        )
    except Exception as exc:
        raise RuntimeBrokerError(f"infrastructure-service unreachable for {operation}: {type(exc).__name__}") from None
    try:
        body = response.json()
    except Exception:
        body = {}
    if response.status_code != 200:
        reason = body.get("error") if isinstance(body, dict) else None
        raise RuntimeBrokerError(reason or f"{operation} refused (HTTP {response.status_code})")
    if not isinstance(body, dict):
        raise RuntimeBrokerError(f"{operation} returned a malformed response")
    return body
