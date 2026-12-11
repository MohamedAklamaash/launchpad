import hashlib
import re
import uuid
from typing import ClassVar

from api.cloud_providers.adapters.base import (
    BindingMismatch,
    IdentityCallbackAdapter,
    IdentityError,
    ProvisioningUnavailable,
    demo_suffix,
    demo_vm_host_lines,
)
from api.cloud_providers.azure.terraform import LAYOUT
from shared.cloud_catalog import is_vm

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


class _ClientSecretTrust:
    """The customer's own app registration; its client secret is sealed on the infrastructure."""

    def client_credentials(self, infra) -> dict:
        from api.services.provider_onboarding import open_provider_credential
        from api.services.provisioning_messages import AZURE_NO_SECRET

        if not infra.provider_credential:
            raise ProvisioningUnavailable(AZURE_NO_SECRET)
        return {
            "ARM_CLIENT_ID": _uuid((infra.provider_identity or {}).get("client_id"), "client_id"),
            "ARM_CLIENT_SECRET": open_provider_credential(infra.provider_credential),
        }


class _ConsentTrust:
    """Launchpad's multi-tenant app, consented in the customer's tenant; signs in with the platform
    certificate, so nothing customer-specific is stored."""

    def client_credentials(self, infra) -> dict:
        from api.cloud_providers.azure import platform_identity
        from api.cloud_providers.azure.credentials import pkcs12_bundle
        from api.services.provisioning_messages import AZURE_NO_PLATFORM_APP

        try:
            return {
                "ARM_CLIENT_ID": platform_identity.client_id(),
                "ARM_CLIENT_CERTIFICATE": pkcs12_bundle(platform_identity.certificate()),
            }
        except platform_identity.PlatformIdentityError:
            raise ProvisioningUnavailable(AZURE_NO_PLATFORM_APP) from None


CLIENT_SECRET = "client_secret"
CONSENT = "consent"
TRUST_MODES = {CLIENT_SECRET: _ClientSecretTrust(), CONSENT: _ConsentTrust()}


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
            from api.services.provisioning_messages import AZURE_NO_RESOURCE_GROUP

            raise ValueError(AZURE_NO_RESOURCE_GROUP)
        return resource_group

    def _scripted_resource_group(self, infra) -> str:
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        return identity.get("resource_group") or f"launchpad-{str(infra.id).split('-')[-1]}"

    def access_scope(self, infra) -> tuple:
        return (infra.code, self._scripted_resource_group(infra))

    def exit_context(self, infra) -> dict:
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        subscription = infra.code or "<subscription id>"
        resource_group = self._scripted_resource_group(infra)
        return {
            "subscription_id": subscription,
            "tenant_id": identity.get("tenant_id") or "<tenant id>",
            "client_id": identity.get("client_id") or "<client id>",
            "resource_group": resource_group,
            "scope": f"/subscriptions/{subscription}/resourceGroups/{resource_group}",
            "role_name": f"{self.policy_module().role_name_prefix()} {resource_group} {subscription[:8]}",
            "app_name": f"launchpad-{resource_group}",
            "secret_name": f"launchpad-{infra.id}"[:40],
        }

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

    def trust_mode(self, infra) -> str:
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        mode = identity.get("trust_mode") or CLIENT_SECRET
        return mode if mode in TRUST_MODES else CLIENT_SECRET

    def provisioning_credentials(self, infra) -> dict:
        identity = infra.provider_identity or {}
        base = {
            "ARM_TENANT_ID": _uuid(identity.get("tenant_id"), "tenant_id"),
            "ARM_SUBSCRIPTION_ID": self.normalize_code(infra.code),
        }
        return {**base, **TRUST_MODES[self.trust_mode(infra)].client_credentials(infra)}

    def ensure_state_backend(self, infra, credentials) -> None:
        from api.cloud_providers.azure.state_backend import (
            StateBackendError,
            ensure_state_backend,
        )

        try:
            ensure_state_backend(
                credentials=credentials,
                resource_group=self.terraform_scope(infra),
                region=infra.region,
                account=self.terraform_identity(infra)["state_account"],
            )
        except StateBackendError as e:
            raise ProvisioningUnavailable(str(e)) from None

    def runtime_context(self, infra, environment) -> dict:
        from api.cloud_providers.azure.cluster_access import (
            ClusterAccessError,
            parse_resource_id,
        )
        from api.cloud_providers.terraform_layout import resource_name
        from api.services import provisioning_messages as msg

        subscription, resource_group = self.normalize_code(infra.code), self.terraform_scope(infra)
        try:
            parse_resource_id(environment.cluster_arn, "Microsoft.App/managedEnvironments",
                              subscription_id=subscription, resource_group=resource_group)
        except ClusterAccessError as e:
            raise ProvisioningUnavailable(str(e)) from None
        registry = str(environment.ecr_repository_url or "")
        if not re.fullmatch(r"[a-z0-9]{5,50}\.azurecr\.io", registry):
            raise ProvisioningUnavailable(msg.NO_REGISTRY)
        return {
            "subscription": subscription,
            "tenant": _uuid((infra.provider_identity or {}).get("tenant_id"), "tenant_id"),
            "resource_group": resource_group,
            "region": infra.region,
            "environment_id": environment.cluster_arn,
            "registry": registry,
            "identity_id": (
                f"/subscriptions/{subscription}/resourceGroups/{resource_group}/providers/"
                f"Microsoft.ManagedIdentity/userAssignedIdentities/{resource_name(infra.id)}-workloads"
            ),
            "arm_base": "https://management.azure.com",
            "loganalytics_base": "https://api.loganalytics.io",
        }

    def runtime_token(self, infra, audience) -> str:
        from api.cloud_providers.azure.cluster_access import (
            ClusterAccessError,
            token_for_audience,
        )

        try:
            return token_for_audience(self.provisioning_credentials(infra), audience)
        except ClusterAccessError as e:
            raise ProvisioningUnavailable(str(e)) from None

    def cluster_access(self, infra, environment) -> dict:
        from api.cloud_providers.azure.cluster_access import (
            ClusterAccessError,
            cluster_access,
        )

        credentials = self.provisioning_credentials(infra)
        try:
            return cluster_access(
                credentials, cluster_id=environment.cluster_arn, resource_group=self.terraform_scope(infra),
            )
        except ClusterAccessError as e:
            raise ProvisioningUnavailable(str(e)) from None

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
        elif is_vm(compute_type):
            cluster = f"{base}/Microsoft.Compute/virtualMachines/{name}-vm"
            endpoint = f"{name}-vm.{region}.cloudapp.azure.com"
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
        elif is_vm(infra.compute_type):
            lines.append(f"[MOCK] creating VM {names['name']}-vm (Standard_B2s) with public IP {names['endpoint']}")
            lines += demo_vm_host_lines(names["endpoint"])
        else:
            lines.append(f"[MOCK] creating AKS cluster {names['name']} with the app routing add-on")
        lines.append(f"[MOCK] creating container registry {names['registry']}")
        return lines
