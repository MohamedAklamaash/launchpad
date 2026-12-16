"""F10 ports: every catalog provider has exactly one adapter, provider-specific logic lives
only in api/cloud_providers/, and the generic paths (create, onboarding, policy refresh)
behave per provider through the adapter."""
import re
import uuid
from pathlib import Path

import pytest
from api.cloud_providers.adapters.base import (
    BindingMismatch,
    CloudProviderAdapter,
    IdentityError,
)
from api.cloud_providers.registry import ADAPTERS, adapter_for, missing_adapters
from shared.cloud_catalog import PROVIDER_IDS

API = Path(__file__).resolve().parents[1]

PROVIDER_BRANCH = re.compile(
    r"CloudProvider\.(AWS|GCP|AZURE)|cloud_provider\s*(==|!=)|==\s*['\"](aws|gcp|azure)['\"]"
)
COMPUTE_BRANCH = re.compile(
    r"ComputeType\.(EKS|ECS_FARGATE|GKE_AUTOPILOT|CLOUD_RUN|AKS|CONTAINER_APPS)"
    r"|compute_type\s*(==|!=|in)\s*['\"(]"
)

# AWS-internal modules that predate the ports (terraform generation, EKS bootstrap, ECS/EKS
# cost and TLS paths). They may keep their branches; nothing may add a new one outside
# api/cloud_providers/. Lower a count when you move a branch behind an adapter.
PROVIDER_BRANCH_ALLOWED = {"common/utils/enforce_rightsizing.py": 2}
COMPUTE_BRANCH_ALLOWED = {
    "mock/aws_fixtures.py": 1, "models/infrastructure.py": 1, "services/cfn_onboarding.py": 3,
    "services/cost_service.py": 1, "services/custom_domain_service.py": 1, "services/database_service.py": 1,
    "services/host_readiness.py": 1, "services/worker_cert_recheck.py": 2, "views/capabilities.py": 2,
    "management/commands/run_worker.py": 1, "services/exit_export.py": 2, "services/eks_teardown.py": 1,
    "services/terraform_config.py": 1, "services/terraform_worker.py": 11, "services/evidence_pack.py": 4,
}


def _counts(pattern):
    counts = {}
    for path in API.rglob("*.py"):
        rel = path.relative_to(API).as_posix()
        if rel.startswith(("tests/", "cloud_providers/", "migrations/")):
            continue
        hits = len(pattern.findall(path.read_text()))
        if hits:
            counts[rel] = hits
    return counts


@pytest.mark.parametrize("pattern,allowed", [
    (PROVIDER_BRANCH, PROVIDER_BRANCH_ALLOWED), (COMPUTE_BRANCH, COMPUTE_BRANCH_ALLOWED),
], ids=["provider", "compute"])
def test_no_new_provider_or_compute_branches_outside_the_adapters(pattern, allowed):
    grown = {f: n for f, n in _counts(pattern).items() if n > allowed.get(f, 0)}
    assert not grown, (
        f"provider/compute branching outside api/cloud_providers/: {grown}. Put the decision behind "
        "the provider adapter (api/cloud_providers/adapters/) or the catalog instead."
    )


def test_every_catalog_provider_has_exactly_one_adapter():
    assert missing_adapters() == []
    assert set(ADAPTERS) == set(PROVIDER_IDS)
    for provider_id, adapter in ADAPTERS.items():
        assert isinstance(adapter, CloudProviderAdapter)
        assert adapter.provider_id == provider_id == adapter.catalog.id


def test_adapter_lookup_is_case_insensitive_and_unknown_is_none():
    assert adapter_for("GCP") is ADAPTERS["gcp"]
    assert adapter_for("digital_ocean") is None
    assert adapter_for(None) is None


@pytest.mark.parametrize("demo", [True, False])
def test_availability_is_ga_or_demo(settings, demo):
    settings.DEMO_MODE = demo
    assert ADAPTERS["aws"].available() is True
    assert ADAPTERS["gcp"].available() is demo
    assert ADAPTERS["azure"].available() is demo


@pytest.mark.parametrize("provider,raw,expected", [
    ("aws", "210987654321", "210987654321"),
    ("gcp", " Acme-Prod-1 ", "acme-prod-1"),
    ("azure", "6F1C2B9E-1D2A-4C3B-9E8F-0A1B2C3D4E5F", "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"),
])
def test_normalize_code(provider, raw, expected):
    assert ADAPTERS[provider].normalize_code(raw) == expected


@pytest.mark.parametrize("provider,raw", [("aws", ""), ("gcp", "x"), ("azure", "not-a-uuid"), ("gcp", None)])
def test_normalize_code_rejects(provider, raw):
    with pytest.raises(ValueError):
        ADAPTERS[provider].normalize_code(raw)


def test_region_resolution_per_provider():
    assert ADAPTERS["gcp"].resolve_region("europe-west1", None) == ("europe-west1", None)
    with pytest.raises(ValueError, match="region is required for Google Cloud"):
        ADAPTERS["gcp"].resolve_region(None, None)
    assert ADAPTERS["aws"].resolve_region(None, {"aws_region": "us-east-2"}) == ("us-east-2", {"aws_region": "us-east-2"})
    assert ADAPTERS["aws"].resolve_region("eu-west-1", {}) == ("eu-west-1", {"aws_region": "eu-west-1"})
    assert ADAPTERS["aws"].resolve_region(None, None) == (None, None)


def test_identity_validation_is_per_adapter():
    gcp = ADAPTERS["gcp"]
    public, secret = gcp.validate_identity(
        "acme-prod-1", {"project_id": "acme-prod-1",
                        "service_account_email": "launchpad-deployer@acme-prod-1.iam.gserviceaccount.com"},
        {}, is_mock=False)
    assert public["project_id"] == "acme-prod-1" and secret is None
    with pytest.raises(IdentityError):
        gcp.validate_identity("acme-prod-1", {"project_id": "acme-prod-1",
                                              "service_account_email": "d-ploy@acme-prod-1.iam.gserviceaccount.com"},
                              {}, is_mock=False)
    with pytest.raises(BindingMismatch):
        gcp.validate_identity("acme-prod-1", {"project_id": "other-1"}, {}, is_mock=False)
    with pytest.raises(IdentityError):
        ADAPTERS["azure"].validate_identity(
            str(uuid.UUID(int=1)), {"subscription_id": str(uuid.UUID(int=1)), "tenant_id": "x"}, {}, is_mock=True)


def test_only_aws_carries_a_platform_principal_and_provisions_today():
    assert ADAPTERS["gcp"].platform_principal() == (None, None)
    assert ADAPTERS["azure"].platform_principal() == (None, None)
    assert ADAPTERS["aws"].provisions_environment is True


def test_preview_policy_versions_come_from_the_providers_own_policy_data():
    from api.cloud_providers.azure import policy_data as azure_policy
    from api.cloud_providers.gcp import policy_data as gcp_policy

    assert ADAPTERS["gcp"].current_policy_version() == gcp_policy.current_version()
    assert ADAPTERS["azure"].required_policy_version("aks") == azure_policy.required_version_for("aks")
    assert ADAPTERS["gcp"].parse_reported_policy_version(10_000) == gcp_policy.current_version()
    assert ADAPTERS["gcp"].parse_reported_policy_version("junk") is None


# ── policy refresh (X-API-Key) for gcp/azure ─────────────────────────────────────────

@pytest.fixture
def refresh(db):
    from api.models.infrastructure import Infrastructure
    from api.models.script_api_key import ScriptApiKey
    from api.models.user import User
    from api.views.script_api_key import infrastructure_policy_refresh_callback
    from rest_framework.test import APIRequestFactory

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name="p", cloud_provider="gcp", compute_type="cloud_run", max_cpu=4, max_memory=8,
        code="acme-prod-1", organization_id=uuid.uuid4(),
    )
    plaintext = ScriptApiKey.issue(user)

    def post(**payload):
        body = {"infra_id": str(infra.id), "account_id": "acme-prod-1", "provider": "gcp", "policy_version": 1,
                **payload}
        request = APIRequestFactory().post("/x/", body, format="json", HTTP_X_API_KEY=plaintext)
        return infrastructure_policy_refresh_callback(request)

    return infra, post


def test_gcp_policy_refresh_records_against_the_gcp_policy(refresh, settings):
    from api.cloud_providers.gcp import policy_data as gcp_policy

    settings.ORGS_ENABLED = False
    infra, post = refresh
    response = post(policy_version=10_000)
    assert response.status_code == 201
    infra.refresh_from_db()
    assert infra.policy_version == gcp_policy.current_version()


@pytest.mark.parametrize("payload,message", [
    ({"account_id": "other-project-9"}, "account_id does not match this infrastructure's Google Cloud account"),
    ({"provider": "azure"}, "provider does not match this infrastructure"),
])
def test_gcp_policy_refresh_rejects_a_mismatched_binding_or_provider(refresh, settings, payload, message):
    settings.ORGS_ENABLED = False
    infra, post = refresh
    response = post(**payload)
    assert response.status_code == 400
    assert response.data["error"] == message
    infra.refresh_from_db()
    assert infra.policy_version is None


def test_azure_policy_refresh_audit_row_keeps_the_whole_subscription_id(db, settings):
    from api.models.infrastructure import Infrastructure
    from api.models.policy_refresh_event import PolicyRefreshEvent
    from api.models.script_api_key import ScriptApiKey
    from api.models.user import User
    from api.views.script_api_key import infrastructure_policy_refresh_callback
    from rest_framework.test import APIRequestFactory

    settings.ORGS_ENABLED = False
    subscription = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name="az", cloud_provider="azure", compute_type="aks", max_cpu=4, max_memory=8,
        code=subscription, organization_id=uuid.uuid4(),
    )
    plaintext = ScriptApiKey.issue(user)
    request = APIRequestFactory().post("/x/", {
        "infra_id": str(infra.id), "account_id": subscription, "provider": "azure", "policy_version": 1,
    }, format="json", HTTP_X_API_KEY=plaintext)
    assert infrastructure_policy_refresh_callback(request).status_code == 201
    assert PolicyRefreshEvent.objects.get(infrastructure=infra).account_id == subscription
