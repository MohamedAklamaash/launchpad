import hashlib
import re
import uuid
from datetime import datetime
from typing import ClassVar
from urllib.parse import urlencode, urlsplit

from api.cloud_providers.adapters.base import (
    BindingMismatch,
    IdentityCallbackAdapter,
    IdentityError,
    OnboardingRejected,
    ProvisioningUnavailable,
    demo_suffix,
    demo_vm_host_lines,
)
from api.cloud_providers.azure.terraform import LAYOUT
from django.conf import settings
from shared.cloud_catalog import is_vm

TAG_RECHECK_SECONDS = 600
ADMIN_CONSENT_URL = "https://login.microsoftonline.com/organizations/v2.0/adminconsent"
CONSENT_SCOPE = "https://graph.microsoft.com/.default"
_RESOURCE_GROUP = re.compile(r"[-\w.()]{1,89}[-\w()]")
_MAX_SECRET_LENGTH = 512
_DB_HOST_SUFFIX = {
    "postgres": "postgres.database.azure.com",
    "mysql": "mysql.database.azure.com",
    "redis": "redis.cache.windows.net",
}


def _redirect_uri() -> str:
    return getattr(settings, "AZURE_CONSENT_REDIRECT_URI", "") or ""


def _uuid(value, field):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise IdentityError(f"identity.{field} must be a UUID") from None


class _ClientSecretTrust:
    """The customer's own app registration; its client secret is sealed on the infrastructure."""

    def client_credentials(self, infra, tenant_id) -> dict:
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
    certificate, so nothing customer-specific is stored. Only a signed assertion for this tenant
    leaves the process; the private key does not."""

    def client_credentials(self, infra, tenant_id) -> dict:
        from api.cloud_providers.azure import platform_identity
        from api.cloud_providers.azure.credentials import (
            TERRAFORM_ASSERTION_LIFETIME_SECONDS,
            client_assertion,
        )
        from api.services.provisioning_messages import AZURE_NO_PLATFORM_APP

        try:
            client_id = platform_identity.client_id()
            assertion = client_assertion(platform_identity.certificate(), tenant_id=tenant_id, client_id=client_id,
                                         lifetime=TERRAFORM_ASSERTION_LIFETIME_SECONDS)
        except platform_identity.PlatformIdentityError:
            raise ProvisioningUnavailable(AZURE_NO_PLATFORM_APP) from None
        return {"ARM_CLIENT_ID": client_id, "ARM_USE_OIDC": "true", "ARM_OIDC_TOKEN": assertion}


CLIENT_SECRET = "client_secret"
CONSENT = "consent"
TRUST_MODES = {CLIENT_SECRET: _ClientSecretTrust(), CONSENT: _ConsentTrust()}


class AzureAdapter(IdentityCallbackAdapter):
    provider_id = "azure"
    policy_module_path = "api.cloud_providers.azure.policy_data"
    terraform_layout = LAYOUT
    engine_ports: ClassVar[dict] = {"postgres": 5432, "mysql": 3306, "redis": 6380}
    non_secret_env: ClassVar[frozenset] = frozenset({"ARM_USE_OIDC"})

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
        if identity.get("trust_mode") == CONSENT:
            return self._validate_consent_identity(public, credentials), None
        secret = credentials.get("client_secret") if isinstance(credentials, dict) else None
        if secret in (None, ""):
            if not is_mock:
                raise IdentityError("credentials.client_secret is required")
            return public, None
        if not isinstance(secret, str) or len(secret) > _MAX_SECRET_LENGTH:
            raise IdentityError("credentials.client_secret is invalid")
        return public, secret

    def _validate_consent_identity(self, public, credentials):
        from api.cloud_providers.azure import platform_identity

        if credentials:
            raise IdentityError("consent onboarding sends no credentials")
        try:
            platform_app = platform_identity.client_id()
        except platform_identity.PlatformIdentityError:
            platform_app = None
        if platform_app is None or not platform_identity.configured():
            raise IdentityError("this Launchpad deployment has no Azure app for consent onboarding")
        if public["client_id"] != platform_app:
            raise IdentityError("identity.client_id is not Launchpad's Azure app")
        if "resource_group" not in public:
            raise IdentityError("identity.resource_group is required")
        return {**public, "trust_mode": CONSENT}

    def default_trust_mode(self):
        from api.cloud_providers.azure import platform_identity

        if getattr(settings, "AZURE_DEFAULT_TRUST_MODE", CONSENT) == CONSENT and _redirect_uri() \
                and platform_identity.configured():
            return CONSENT
        return CLIENT_SECRET

    def onboarding_extras(self, infra) -> dict:
        from api.cloud_providers.azure import platform_identity
        from api.services.provider_consent import issue_state

        if self.default_trust_mode() != CONSENT:
            return {}
        client_id = platform_identity.client_id()
        query = urlencode({
            "client_id": client_id,
            "scope": CONSENT_SCOPE,
            "redirect_uri": _redirect_uri(),
            "state": issue_state(infra, CONSENT),
        })
        return {"consent": {"url": f"{ADMIN_CONSENT_URL}?{query}", "client_id": client_id}}

    def consent_status(self, infra):
        from api.services.provider_consent import consent_record

        record = consent_record(infra)
        if not record:
            return None
        return {"trust_mode": record.get("trust_mode"), "granted": bool(record.get("tenant_id")),
                "tenant_id": record.get("tenant_id")}

    def complete_consent(self, infra, nonce, params) -> str:
        from api.services import provider_consent

        if params.get("error") or str(params.get("admin_consent") or "").lower() != "true":
            return provider_consent.DENIED
        try:
            tenant = str(uuid.UUID(str(params.get("tenant"))))
        except ValueError:
            return provider_consent.INVALID
        required = (infra.provider_identity or {}).get("tenant_id") if infra.is_cloud_authenticated else None
        return provider_consent.bind_tenant(infra.id, nonce, tenant, required_tenant=required)

    def consent_return_url(self, infra, outcome):
        parts = urlsplit(_redirect_uri())
        if not parts.scheme or not parts.netloc:
            return None
        return f"{parts.scheme}://{parts.netloc}/dashboard/infrastructures/{infra.id}?{urlencode({'consent': outcome})}"

    def check_binding(self, infra, public) -> None:
        from api.services.provider_consent import bound_tenant

        if public.get("trust_mode") != CONSENT or infra.is_mock:
            return
        tenant = bound_tenant(infra)
        if not tenant:
            raise OnboardingRejected(409, {
                "error": "Grant admin consent for Launchpad's Azure app first (the consent link on the setup "
                         "page), then run the same command again.",
                "code": "consent_required",
            })
        if tenant != public["tenant_id"]:
            raise OnboardingRejected(403, {
                "error": "This tenant is not the one that granted admin consent for this infrastructure.",
                "code": "consent_tenant_mismatch",
            })
        self._verify_consent_access(infra, public["tenant_id"], public["resource_group"])

    def _verify_consent_access(self, infra, tenant_id, resource_group, *, error=None):
        """Real mode only: Launchpad's app reads the resource group in that tenant and finds this
        infrastructure's tag, which only the customer's own script can write."""
        from api.cloud_providers.azure.state_backend import (
            StateBackendError,
            verify_resource_group_access,
        )

        if not self.provisions_for_real(infra.compute_type):
            return
        try:
            credentials = {"ARM_TENANT_ID": tenant_id, "ARM_SUBSCRIPTION_ID": self.normalize_code(infra.code),
                           **TRUST_MODES[CONSENT].client_credentials(infra, tenant_id)}
            verify_resource_group_access(credentials, resource_group, infra_id=infra.id)
        except (StateBackendError, ProvisioningUnavailable) as e:
            if error is not None:
                raise error(str(e)) from None
            raise OnboardingRejected(409, {"error": str(e), "code": "consent_access_pending",
                                           "retry_after_seconds": 30}) from None

    def apply_policy_refresh(self, infra, data) -> None:
        from api.cloud_providers.azure import platform_identity
        from api.models.infrastructure import Infrastructure

        reported = str(data.get("trust_mode") or CLIENT_SECRET).lower()
        current = self.trust_mode(infra)
        if reported == current:
            return
        if current == CONSENT:
            raise OnboardingRejected(409, {
                "error": "This infrastructure uses Launchpad's Azure app. Copy the current Refresh command "
                         "from the dashboard; the command you ran set up a separate app registration that "
                         "you can delete.",
                "code": "trust_mode_mismatch",
            })
        if reported != CONSENT or not platform_identity.configured():
            raise OnboardingRejected(409, {"error": "This Launchpad deployment has no Azure app to switch to.",
                                           "code": "consent_unavailable"})
        if not infra.is_cloud_authenticated:
            raise OnboardingRejected(409, {"error": "Finish connecting this infrastructure before switching it.",
                                           "code": "not_onboarded"})
        identity = dict(infra.provider_identity or {})
        if not infra.is_mock:
            if str(data.get("tenant_id") or "").lower() != str(identity.get("tenant_id") or ""):
                raise OnboardingRejected(403, {"error": "tenant_id does not match this infrastructure's tenant"})
            self._verify_consent_access(infra, identity["tenant_id"], self.terraform_scope(infra))
        identity.update(trust_mode=CONSENT, client_id=platform_identity.client_id())
        Infrastructure.objects.filter(id=infra.id).update(provider_identity=identity, provider_credential=None)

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

    def exit_template(self, infra) -> str:
        return "exit.consent.json" if self.trust_mode(infra) == CONSENT else "exit.json"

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
        mode = self.trust_mode(infra)
        if mode == CONSENT:
            self._ensure_tag_verified(infra, base["ARM_TENANT_ID"])
        return {**base, **TRUST_MODES[mode].client_credentials(infra, base["ARM_TENANT_ID"])}

    def _ensure_tag_verified(self, infra, tenant_id):
        """Every real use of Launchpad's shared app for this infrastructure (Terraform apply and destroy,
        cluster access, runtime tokens) first proves the customer's tag is still on the resource group,
        at most TAG_RECHECK_SECONDS ago, so removing the tag revokes Launchpad promptly."""
        from api.models.infrastructure import Infrastructure
        from api.services.provider_consent import consent_record
        from django.utils import timezone

        if not self.provisions_for_real(infra.compute_type):
            return
        record = consent_record(infra)
        verified_at = record.get("tag_verified_at")
        now = timezone.now()
        if verified_at and (now - datetime.fromisoformat(verified_at)).total_seconds() < TAG_RECHECK_SECONDS:
            return
        self._verify_consent_access(infra, tenant_id, self.terraform_scope(infra), error=ProvisioningUnavailable)
        record["tag_verified_at"] = now.isoformat()
        Infrastructure.objects.filter(id=infra.id).update(provider_consent=record)
        infra.provider_consent = record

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
