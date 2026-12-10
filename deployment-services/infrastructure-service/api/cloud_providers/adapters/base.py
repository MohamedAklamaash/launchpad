import importlib

from django.conf import settings
from shared.cloud_catalog import GA, get_provider


class OnboardingRejected(Exception):
    def __init__(self, status_code, body):
        super().__init__(body.get("error"))
        self.status_code = status_code
        self.body = body

    @classmethod
    def from_response(cls, response):
        return cls(response.status_code, dict(response.data))


class BindingMismatch(Exception):
    pass


class IdentityError(ValueError):
    pass


class CloudProviderAdapter:
    provider_id = None
    policy_module_path = None
    provisions_environment = False

    @property
    def catalog(self):
        return get_provider(self.provider_id)

    @property
    def label(self):
        return self.catalog.label

    def available(self) -> bool:
        return self.catalog.status == GA or bool(getattr(settings, "DEMO_MODE", False))

    def compute_enabled(self, compute_type) -> bool:
        return True

    def normalize_code(self, raw) -> str:
        raise NotImplementedError

    def resolve_region(self, region, metadata):
        ids = self.catalog.region_ids()
        if region is None:
            raise ValueError(f"region is required for {self.label}. Must be one of: {', '.join(ids)}.")
        if region not in ids:
            raise ValueError(f"Invalid region for {self.label}. Must be one of: {', '.join(ids)}.")
        return region, metadata

    def check_platform_ready(self) -> None:
        return None

    def platform_principal(self):
        return None, None

    def policy_module(self):
        try:
            return importlib.import_module(self.policy_module_path)
        except ImportError:
            return None

    def current_policy_version(self):
        module = self.policy_module()
        return module.current_version() if module is not None else None

    def required_policy_version(self, compute_type):
        module = self.policy_module()
        return module.required_version_for(compute_type) if module is not None else None

    def parse_reported_policy_version(self, raw):
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            return None
        if value < 1:
            return None
        ceiling = self.current_policy_version()
        return min(value, ceiling) if ceiling is not None else None

    def binding_matches(self, infra, account_id) -> bool:
        return str(infra.code) == str(account_id)

    def refuse_provisioning(self, infra):
        if not self.available():
            return OnboardingRejected(409, {
                "error": f"{self.label} is in Preview and is only available on demo deployments for now.",
                "code": "provider_preview_unavailable",
            })
        return None

    def complete_onboarding(self, data, infra) -> dict:
        raise NotImplementedError


class IdentityCallbackAdapter(CloudProviderAdapter):
    def binding_matches(self, infra, account_id) -> bool:
        try:
            return self.normalize_code(str(account_id)) == str(infra.code)
        except ValueError:
            return False

    def validate_identity(self, code, identity, credentials, *, is_mock):
        raise NotImplementedError

    def complete_onboarding(self, data, infra) -> dict:
        from api.models.infrastructure import Infrastructure
        from api.services import onboarding
        from api.services.provider_onboarding import (
            claim_provider_onboarding,
            seal_provider_credential,
        )
        from api.views.aws_availability import mock_script_rejection

        claimed = str(data.get("provider") or "").lower()
        if not claimed:
            raise OnboardingRejected(400, {"error": "Not an AWS infrastructure"})
        if claimed != self.provider_id:
            raise OnboardingRejected(400, {"error": "provider does not match this infrastructure"})
        refused = mock_script_rejection(data)
        if refused is not None:
            raise OnboardingRejected.from_response(refused)
        refused = self.refuse_provisioning(infra)
        if refused is not None:
            raise refused
        identity = data.get("identity")
        if not isinstance(identity, dict):
            raise OnboardingRejected(400, {"error": "identity is required"})
        try:
            public, secret = self.validate_identity(
                str(infra.code or "").strip().lower(), identity, data.get("credentials") or {},
                is_mock=infra.is_mock,
            )
        except IdentityError as e:
            raise OnboardingRejected(400, {"error": str(e)}) from None

        sealed = seal_provider_credential(secret) if secret else None
        if not claim_provider_onboarding(infra, public, sealed):
            raise onboarding.OnboardingTokenClaimFailed()
        infra.refresh_from_db()
        version = Infrastructure.parse_reported_policy_version(data.get("policy_version"), infra.cloud_provider)
        return onboarding.finish_onboarding(infra, policy_version=version)
