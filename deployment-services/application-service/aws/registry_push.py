"""Push credential for the platform builder, per provider.

AWS keeps its STS-scoped ECR credential (platform_builder_credentials.mint_push_credential).
Every other provider gets a short-lived, registry-scoped credential from infrastructure-service's
runtime-operation broker (registry_login), which alone holds the provider credential.
"""
import re
from datetime import UTC, datetime, timedelta

from aws.platform_builder_credentials import PushCredential

NATIVE_PUSH_PROVIDERS = frozenset({"aws"})
_REGISTRY_HOST = re.compile(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?")


class PushCredentialUnavailable(ValueError):
    pass


def _brokered_push_credential(infrastructure, environment) -> PushCredential:
    from api.runtimes import broker

    try:
        result = broker.run_operation(infrastructure.id, "registry_login", {})
    except broker.RuntimeBrokerError as e:
        raise PushCredentialUnavailable(str(e)) from None
    expected = str(environment.ecr_repository_url or "").split("/", 1)[0]
    registry = str(result.get("registry") or "")
    if not _REGISTRY_HOST.fullmatch(registry) or registry != expected:
        raise PushCredentialUnavailable("registry_login returned a credential for a different registry")
    if not result.get("username") or not result.get("password"):
        raise PushCredentialUnavailable("registry_login returned no credential")
    ttl = int(result.get("expires_in") or 3600)
    return PushCredential(
        registry=registry, username=str(result["username"]), password=str(result["password"]),
        expires_at=datetime.now(UTC) + timedelta(seconds=ttl),
    )


def push_credential_for(infrastructure, environment, repository_name: str, *, native) -> PushCredential:
    if str(infrastructure.cloud_provider or "").lower() in NATIVE_PUSH_PROVIDERS:
        return native(infrastructure, repository_name)
    return _brokered_push_credential(infrastructure, environment)
