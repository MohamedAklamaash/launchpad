import re
import uuid

from api.cloud_providers.adapters.base import (
    BindingMismatch,
    IdentityCallbackAdapter,
    IdentityError,
)

_RESOURCE_GROUP = re.compile(r"[-\w.()]{1,89}[-\w()]")
_MAX_SECRET_LENGTH = 512


def _uuid(value, field):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise IdentityError(f"identity.{field} must be a UUID") from None


class AzureAdapter(IdentityCallbackAdapter):
    provider_id = "azure"
    policy_module_path = "api.cloud_providers.azure.policy_data"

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
