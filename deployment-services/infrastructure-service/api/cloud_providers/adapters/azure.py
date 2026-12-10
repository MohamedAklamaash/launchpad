import hashlib
import re
import uuid
from typing import ClassVar

from api.cloud_providers.adapters.base import (
    BindingMismatch,
    IdentityCallbackAdapter,
    IdentityError,
    demo_suffix,
)
from api.cloud_providers.azure.terraform import LAYOUT

_RESOURCE_GROUP = re.compile(r"[-\w.()]{1,89}[-\w()]")
_MAX_SECRET_LENGTH = 512
_DB_HOST_SUFFIX = {
    "postgres": "postgres.database.azure.com",
    "mysql": "mysql.database.azure.com",
    "redis": "redis.cache.windows.net",
}


def _uuid(value, field):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise IdentityError(f"identity.{field} must be a UUID") from None


class AzureAdapter(IdentityCallbackAdapter):
    provider_id = "azure"
    policy_module_path = "api.cloud_providers.azure.policy_data"
    terraform_layout = LAYOUT
    engine_ports: ClassVar[dict] = {"postgres": 5432, "mysql": 3306, "redis": 6380}

    def normalize_code(self, raw) -> str:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("Azure subscription ID is required in the 'code' field for Azure infrastructure.")
        try:
            return str(uuid.UUID(raw.strip()))
        except ValueError:
            raise ValueError("Azure subscription ID must be a UUID.") from None

    def validate_identity(self, code, identity, credentials, *, is_mock):
        if str(identity.get("subscription_id") or "").strip().lower() != code:
            raise BindingMismatch()
        public = {
            "tenant_id": _uuid(identity.get("tenant_id"), "tenant_id"),
            "subscription_id": code,
            "client_id": _uuid(identity.get("client_id"), "client_id"),
        }
        resource_group = identity.get("resource_group")
        if resource_group not in (None, ""):
            if not isinstance(resource_group, str) or not _RESOURCE_GROUP.fullmatch(resource_group):
                raise IdentityError("identity.resource_group is not a valid Azure resource group name")
            public["resource_group"] = resource_group
        secret = credentials.get("client_secret") if isinstance(credentials, dict) else None
        if secret in (None, ""):
            if not is_mock:
                raise IdentityError("credentials.client_secret is required")
            return public, None
        if not isinstance(secret, str) or len(secret) > _MAX_SECRET_LENGTH:
            raise IdentityError("credentials.client_secret is invalid")
        return public, secret

    def terraform_scope(self, infra) -> str:
        resource_group = (infra.provider_identity or {}).get("resource_group")
        if not isinstance(resource_group, str) or not _RESOURCE_GROUP.fullmatch(resource_group):
            raise ValueError("Azure provisioning needs the resource group the onboarding script scoped Launchpad to")
        return resource_group

    def terraform_identity(self, infra) -> dict:
        identity = infra.provider_identity or {}
        subscription = self.normalize_code(infra.code)
        scope = self.terraform_scope(infra)
        digest = hashlib.sha256(f"{subscription}/{scope}".encode()).hexdigest()
        return {
            "subscription_id": subscription,
            "tenant_id": _uuid(identity.get("tenant_id"), "tenant_id"),
            "state_account": f"lptf{digest[:20]}",
        }

    def _resource_group(self, infra, name):
        identity = infra.provider_identity or {}
        return identity.get("resource_group") or f"{name}-rg"

    def demo_names(self, infra, region, compute_type):
        subscription = infra.code
        name = f"lp-{demo_suffix(infra.id)}"
        base = f"/subscriptions/{subscription}/resourceGroups/{self._resource_group(infra, name)}/providers"
        if compute_type == "container_apps":
            cluster = f"{base}/Microsoft.App/managedEnvironments/{name}-env"
            endpoint = f"{name}-{demo_suffix(name, 8)}.{region}.azurecontainerapps.io"
        else:
            cluster = f"{base}/Microsoft.ContainerService/managedClusters/{name}"
            endpoint = f"{name}.{region}.cloudapp.azure.com"
        return {
            "name": name,
            "network": f"{base}/Microsoft.Network/virtualNetworks/{name}-vnet",
            "cluster": cluster,
            "registry": f"lp{demo_suffix(infra.id, 12)}.azurecr.io",
            "endpoint": endpoint,
        }

    def demo_database_host(self, db, region, account_id, suffix):
        return f"lp-{db.name}-{suffix}.{_DB_HOST_SUFFIX[db.engine]}"

    def demo_secret_ref(self, db, region, account_id, suffix):
        return f"https://lp{suffix}kv.vault.azure.net/secrets/launchpad-{db.name}"

    def demo_stage_lines(self, infra, region, names):
        lines = [
            (
                f"[MOCK] subscription {infra.code}: registering Microsoft.ContainerService, Microsoft.App, "
                "Microsoft.ContainerRegistry and Microsoft.Network"
            ),
            f"[MOCK] creating resource group {self._resource_group(infra, names['name'])} in {region}",
            f"[MOCK] creating virtual network {names['name']}-vnet",
        ]
        if infra.compute_type == "container_apps":
            lines.append(f"[MOCK] creating Container Apps environment {names['name']}-env")
        else:
            lines.append(f"[MOCK] creating AKS cluster {names['name']} with the app routing add-on")
        lines.append(f"[MOCK] creating container registry {names['registry']}")
        return lines
