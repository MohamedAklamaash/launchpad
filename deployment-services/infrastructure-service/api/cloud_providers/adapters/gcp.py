import re

from api.cloud_providers.adapters.base import (
    BindingMismatch,
    IdentityCallbackAdapter,
    IdentityError,
)

_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_SERVICE_ACCOUNT = re.compile(
    r"[a-z][a-z0-9-]{4,28}[a-z0-9]@(?P<project>[a-z][a-z0-9-]{4,28}[a-z0-9])\.iam\.gserviceaccount\.com"
)


class GcpAdapter(IdentityCallbackAdapter):
    provider_id = "gcp"
    policy_module_path = "api.cloud_providers.gcp.policy_data"

    def normalize_code(self, raw) -> str:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("GCP project ID is required in the 'code' field for Google Cloud infrastructure.")
        value = raw.strip().lower()
        if not _PROJECT_ID.fullmatch(value):
            raise ValueError(
                "GCP project ID must be 6-30 characters: lowercase letters, digits and hyphens, "
                "starting with a letter."
            )
        return value

    def validate_identity(self, code, identity, credentials, *, is_mock):
        project_id = str(identity.get("project_id") or "").strip().lower()
        if project_id != code:
            raise BindingMismatch()
        email = str(identity.get("service_account_email") or "").strip().lower()
        match = _SERVICE_ACCOUNT.fullmatch(email)
        if not match or match.group("project") != project_id:
            raise IdentityError(
                "identity.service_account_email must be a service account of the infrastructure's project"
            )
        public = {"project_id": project_id, "service_account_email": email}
        number = identity.get("project_number")
        if number not in (None, ""):
            if not re.fullmatch(r"\d{1,20}", str(number)):
                raise IdentityError("identity.project_number must be numeric")
            public["project_number"] = str(number)
        return public, None
