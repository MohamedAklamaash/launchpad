import os
import re
import uuid

from django.utils import timezone
from shared.cloud_catalog import get_provider
from shared.crypto.github_token import load_keys, open_token, seal
from shared.mode import is_dev_mode

PROVIDER_CREDENTIAL_AAD = b"launchpad:provider-credential:v1"
_MAX_SECRET_LENGTH = 512
_GCP_SERVICE_ACCOUNT = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@(?P<project>[a-z][a-z0-9-]{4,28}[a-z0-9])\.iam\.gserviceaccount\.com")
_AZURE_RESOURCE_GROUP = re.compile(r"[-\w.()]{1,89}[-\w()]")


class ProviderIdentityError(ValueError):
    pass


class ProviderBindingMismatch(Exception):
    pass


def _uuid(value, field):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise ProviderIdentityError(f"identity.{field} must be a UUID") from None


def _gcp_identity(code, identity, credentials, is_mock):
    project_id = str(identity.get("project_id") or "").strip().lower()
    if project_id != code:
        raise ProviderBindingMismatch()
    email = str(identity.get("service_account_email") or "").strip().lower()
    match = _GCP_SERVICE_ACCOUNT.fullmatch(email)
    if not match or match.group("project") != project_id:
        raise ProviderIdentityError(
            "identity.service_account_email must be a service account of the infrastructure's project"
        )
    public = {"project_id": project_id, "service_account_email": email}
    number = identity.get("project_number")
    if number not in (None, ""):
        if not re.fullmatch(r"\d{1,20}", str(number)):
            raise ProviderIdentityError("identity.project_number must be numeric")
        public["project_number"] = str(number)
    return public, None


def _azure_identity(code, identity, credentials, is_mock):
    if str(identity.get("subscription_id") or "").strip().lower() != code:
        raise ProviderBindingMismatch()
    public = {
        "tenant_id": _uuid(identity.get("tenant_id"), "tenant_id"),
        "subscription_id": code,
        "client_id": _uuid(identity.get("client_id"), "client_id"),
    }
    resource_group = identity.get("resource_group")
    if resource_group not in (None, ""):
        if not isinstance(resource_group, str) or not _AZURE_RESOURCE_GROUP.fullmatch(resource_group):
            raise ProviderIdentityError("identity.resource_group is not a valid Azure resource group name")
        public["resource_group"] = resource_group
    secret = credentials.get("client_secret") if isinstance(credentials, dict) else None
    if secret in (None, ""):
        if not is_mock:
            raise ProviderIdentityError("credentials.client_secret is required")
        return public, None
    if not isinstance(secret, str) or len(secret) > _MAX_SECRET_LENGTH:
        raise ProviderIdentityError("credentials.client_secret is invalid")
    return public, secret


_VALIDATORS = {"gcp": _gcp_identity, "azure": _azure_identity}


def validate_identity(provider_id, code, identity, credentials, *, is_mock):
    validator = _VALIDATORS.get(provider_id)
    if validator is None:
        raise ProviderIdentityError("unsupported provider")
    if not isinstance(identity, dict):
        raise ProviderIdentityError("identity is required")
    return validator(str(code or "").strip().lower(), identity, credentials or {}, is_mock)


def _credential_keys():
    from api.common.envs.application import app_config

    return load_keys(os.environ.get("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", ""), is_dev=is_dev_mode(app_config.mode))


def seal_provider_credential(secret):
    return seal(secret, _credential_keys(), aad=PROVIDER_CREDENTIAL_AAD)


def open_provider_credential(sealed):
    secret, _ = open_token(sealed, _credential_keys(), aad=PROVIDER_CREDENTIAL_AAD)
    return secret


def claim_provider_onboarding(infra, identity, sealed_credential) -> bool:
    from api.models.infrastructure import Infrastructure

    return bool(
        Infrastructure.objects.filter(id=infra.id, onboarding_token_used_at__isnull=True).update(
            onboarding_token_used_at=timezone.now(),
            provider_identity=identity,
            provider_credential=sealed_credential,
            is_cloud_authenticated=True,
        )
    )


def provider_label(provider_id):
    provider = get_provider(provider_id)
    return provider.label if provider else str(provider_id)
