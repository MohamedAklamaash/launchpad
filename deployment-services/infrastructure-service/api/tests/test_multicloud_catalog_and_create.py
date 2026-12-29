"""F10 contract: provider catalog, /capabilities, and create-time validation for aws | gcp | azure | byo.
AWS behaviour must not change. GCP and Azure are Beta, BYO is GA with an operator opt-in: creatable on demo deployments, and in
production only when listed in REAL_PROVISIONING_PROVIDERS with their real trust configured."""
import pytest
from api.tests.org_authz_support import (
    add_member,
    call,
    make_db_user,
    make_org,
    token_user,
)
from shared.cloud_catalog import (
    AWS_REGIONS,
    CONTAINERS,
    KUBERNETES,
    PROVIDERS,
    capabilities,
    compute_kind,
    database_engines,
    get_provider,
    is_kubernetes,
)

pytestmark = pytest.mark.django_db

AWS_BODY = {"name": "aws-infra", "cloud_provider": "aws", "code": "210987654321", "max_cpu": 4, "max_memory": 8}
GCP_BODY = {"name": "gcp-infra", "cloud_provider": "gcp", "code": "acme-prod-123", "region": "us-central1",
            "max_cpu": 4, "max_memory": 8}
AZURE_SUB = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
AZURE_BODY = {"name": "az-infra", "cloud_provider": "azure", "code": AZURE_SUB.upper(), "region": "westeurope",
              "max_cpu": 4, "max_memory": 8}


# ── catalog ───────────────────────────────────────────────────────────────────────

def test_catalog_matches_the_contract_enums():
    assert list(PROVIDERS) == ["aws", "gcp", "azure", "byo"]
    assert PROVIDERS["aws"].compute_ids() == ["ecs_fargate", "eks", "ec2"]
    assert PROVIDERS["gcp"].compute_ids() == ["gke_autopilot", "cloud_run", "gce"]
    assert PROVIDERS["azure"].compute_ids() == ["aks", "container_apps", "azure_vm"]
    assert PROVIDERS["gcp"].region_ids() == ["us-central1", "europe-west1", "asia-south1"]
    assert PROVIDERS["azure"].region_ids() == ["eastus", "westeurope", "centralindia"]
    assert database_engines("aws") == ["postgres", "mysql", "redis", "docdb"]
    assert database_engines("gcp") == ["postgres", "mysql", "redis"]
    assert database_engines("azure") == ["postgres", "mysql", "redis"]
    assert PROVIDERS["byo"].compute_ids() == ["byo_k8s"] and PROVIDERS["byo"].region_ids() == []
    assert database_engines("byo") == []
    assert {p.onboarding_script for p in PROVIDERS.values()} == {
        "create_aws_role.sh", "create_gcp_service_account.sh", "create_azure_service_principal.sh",
        "create_k8s_service_account.sh"}


@pytest.mark.parametrize("compute,kind", [
    ("ecs_fargate", CONTAINERS), ("cloud_run", CONTAINERS), ("container_apps", CONTAINERS),
    ("eks", KUBERNETES), ("gke_autopilot", KUBERNETES), ("aks", KUBERNETES), ("byo_k8s", KUBERNETES),
])
def test_every_compute_type_has_a_kind(compute, kind):
    assert compute_kind(compute) == kind
    assert is_kubernetes(compute) is (kind == KUBERNETES)


def test_aws_region_list_is_unchanged_and_still_served():
    from api.views.aws import list_aws_regions
    from rest_framework.test import APIRequestFactory

    response = list_aws_regions(APIRequestFactory().get("/x/"))
    assert response.data == AWS_REGIONS
    assert len(AWS_REGIONS) == 29 and AWS_REGIONS[0] == {"value": "us-east-1", "label": "US East (N. Virginia)"}


def test_capabilities_shape_is_the_contract_shape():
    providers = capabilities(available=lambda p: True, compute_enabled=lambda c: True)
    gcp = next(p for p in providers if p["id"] == "gcp")
    assert set(gcp) == {"id", "label", "status", "available", "regions", "compute", "databases",
                        "default_compute", "discovery", "onboarding"}
    assert {p["id"]: p["default_compute"] for p in providers} == {
        "aws": "ecs_fargate", "gcp": "cloud_run", "azure": "container_apps", "byo": "byo_k8s"}
    assert gcp["status"] == "beta"
    assert gcp["onboarding"] == {"script": "create_gcp_service_account.sh", "shell": "cloud-shell",
                                 "trust_modes": [], "default_trust_mode": None}
    gke = dict(gcp["compute"][0])
    baseline = gke.pop("baseline_cost")
    assert gke == {"id": "gke_autopilot", "label": "GKE Autopilot (Kubernetes)",
                   "kind": "kubernetes", "status": "ga", "enabled": True, "sizing": "managed",
                   "machine_sizes": [], "default_size": {"vcpu": 0.25, "memory_gb": 0.5}}
    assert set(baseline) == {"items", "usd_per_day", "usd_per_month", "as_of", "basis"}
    assert gcp["regions"][0] == {"value": "us-central1", "label": "Iowa (us-central1)"}
    assert gcp["databases"][0] == {"engine": "postgres", "label": "Cloud SQL for PostgreSQL",
                                   "usd_per_day": {"default": 0.25, "db-f1-micro": 0.25, "db-g1-small": 0.83,
                                                   "db-custom-1-3840": 1.24}}


# ── /capabilities ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("demo", [True, False])
def test_capabilities_endpoint_lists_all_providers_and_gates_beta_ones_to_demo(settings, demo):
    from api.views.capabilities import list_capabilities
    from rest_framework.test import APIRequestFactory

    settings.DEMO_MODE = demo
    settings.EKS_ENABLED = False
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    data = list_capabilities(APIRequestFactory().get("/x/")).data

    available = {p["id"]: p["available"] for p in data["providers"]}
    assert available == {"aws": True, "gcp": demo, "azure": demo, "byo": demo}
    statuses = {p["id"]: p["status"] for p in data["providers"]}
    assert statuses == {"aws": "ga", "gcp": "beta", "azure": "beta", "byo": "ga"}
    aws = next(p for p in data["providers"] if p["id"] == "aws")
    assert {c["id"]: c["enabled"] for c in aws["compute"]} == {"ecs_fargate": True, "eks": False, "ec2": demo}
    assert [c["value"] for c in data["compute_types"]] == ["ecs_fargate", "eks"]
    assert data["demo_mode"] is demo


# ── create ────────────────────────────────────────────────────────────────────────

@pytest.fixture
def creator(orgs_on, monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.setattr("api.services.infrastructure.InfraQueue", MagicMock())
    org = make_org()
    return token_user(org=org, account_id=add_member(org, "owner"), sub=make_db_user(role="user").id)


def _create(factory, creator, body):
    from api.views.infrastructure import infrastructure_list_create

    return call(factory, infrastructure_list_create, creator, method="post", data=body)


def test_aws_create_is_unchanged(factory, creator):
    resp = _create(factory, creator, AWS_BODY)
    assert resp.status_code == 201
    assert resp.data["cloud_provider"] == "aws"
    assert resp.data["compute_type"] == "ecs_fargate"
    assert resp.data["region"] is None
    assert resp.data["provider_status"] == "ga"
    assert resp.data["provider_identity"] is None


def test_aws_top_level_region_is_mirrored_into_metadata(factory, creator):
    from api.models.infrastructure import Infrastructure

    resp = _create(factory, creator, {**AWS_BODY, "region": "eu-west-1"})
    assert resp.status_code == 201
    infra = Infrastructure.objects.get(id=resp.data["id"])
    assert infra.region == "eu-west-1"
    assert infra.metadata["aws_region"] == "eu-west-1"


def test_aws_region_from_metadata_fills_the_region_column(factory, creator):
    resp = _create(factory, creator, {**AWS_BODY, "metadata": {"aws_region": "us-east-2"}})
    assert resp.status_code == 201
    assert resp.data["region"] == "us-east-2"


@pytest.mark.parametrize("body,message", [
    ({**AWS_BODY, "region": "eu-west-1", "metadata": {"aws_region": "us-east-2"}}, "must match"),
    ({**AWS_BODY, "region": "mars-1"}, "Invalid region for AWS"),
    ({**AWS_BODY, "compute_type": "gke_autopilot"}, "Invalid compute_type. Must be one of: ecs_fargate, eks, ec2."),
    ({**AWS_BODY, "cloud_provider": "digital_ocean"}, "cloud_provider must be one of: aws, gcp, azure, byo."),
])
def test_aws_invalid_combinations_are_400(factory, creator, body, message):
    resp = _create(factory, creator, body)
    assert resp.status_code == 400
    assert message in str(resp.data)


@pytest.mark.parametrize("body", [GCP_BODY, AZURE_BODY])
def test_beta_providers_are_refused_outside_demo(factory, creator, settings, body):
    from api.models.infrastructure import Infrastructure

    settings.DEMO_MODE = False
    resp = _create(factory, creator, body)
    assert resp.status_code == 400
    assert "Beta" in str(resp.data)
    assert not Infrastructure.objects.filter(name=body["name"]).exists()


@pytest.fixture
def demo(settings):
    settings.DEMO_MODE = True


def test_gcp_create_in_demo(factory, creator, demo):
    from api.models.infrastructure import Infrastructure

    resp = _create(factory, creator, {**GCP_BODY, "code": "  ACME-Prod-123 "})
    assert resp.status_code == 201, resp.data
    assert resp.data["cloud_provider"] == "gcp"
    assert resp.data["compute_type"] == "cloud_run"
    assert resp.data["region"] == "us-central1"
    assert resp.data["code"] == "acme-prod-123"
    assert resp.data["provider_status"] == "beta"
    assert resp.data["platform_account_id"] is None and resp.data["platform_user"] is None
    assert resp.data["onboarding_token"]
    assert Infrastructure.objects.get(id=resp.data["id"]).environments.get().status == "PENDING"


def test_azure_create_in_demo_canonicalizes_the_subscription(factory, creator, demo):
    resp = _create(factory, creator, {**AZURE_BODY, "compute_type": "aks"})
    assert resp.status_code == 201, resp.data
    assert resp.data["code"] == AZURE_SUB
    assert resp.data["compute_type"] == "aks"
    assert resp.data["region"] == "westeurope"


@pytest.mark.parametrize("body,message", [
    ({**GCP_BODY, "region": None}, "region is required for Google Cloud"),
    ({**GCP_BODY, "region": "us-east-1"}, "Invalid region for Google Cloud"),
    ({**GCP_BODY, "compute_type": "aks"}, "Must be one of: gke_autopilot, cloud_run"),
    ({**GCP_BODY, "code": "1bad"}, "GCP project ID must be"),
    ({**GCP_BODY, "code": ""}, "GCP project ID is required"),
    ({**AZURE_BODY, "code": "not-a-uuid"}, "Azure subscription ID must be a UUID"),
    ({**AZURE_BODY, "region": "eastus2"}, "Invalid region for Azure"),
    ({**AZURE_BODY, "compute_type": "eks"}, "Must be one of: aks, container_apps"),
])
def test_beta_provider_validation(factory, creator, demo, body, message):
    resp = _create(factory, creator, body)
    assert resp.status_code == 400
    assert message in str(resp.data)


def test_eks_gate_still_applies(factory, creator, settings):
    settings.EKS_ENABLED = False
    resp = _create(factory, creator, {**AWS_BODY, "compute_type": "eks"})
    assert resp.status_code == 400
    assert "EKS (Kubernetes) is not enabled" in str(resp.data)


def test_policy_refresh_flag_never_crashes_for_beta_providers(demo):
    from api.models.infrastructure import Infrastructure
    from api.tests.org_authz_support import make_infra

    infra = make_infra(organization=make_org())
    Infrastructure.objects.filter(id=infra.id).update(cloud_provider="gcp", compute_type="cloud_run", policy_version=1)
    infra.refresh_from_db()
    assert infra.policy_refresh_required() in (True, False)


def test_get_provider_is_case_insensitive():
    assert get_provider("GCP").id == "gcp"
    assert get_provider(None) is None


# ── production: Beta providers for real ───────────────────────────────────────

@pytest.fixture
def production(settings, monkeypatch):
    import base64
    import os

    from api.services import oidc_issuer
    from api.services.provider_onboarding import _credential_keys
    from api.tests.test_oidc_issuer import _pem
    from shared.crypto.github_token import seal

    settings.DEMO_MODE = False
    settings.EKS_ENABLED = False
    settings.VM_ENABLED = False
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", "https://launchpad.example.test")
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", seal(_pem(), _credential_keys(), aad=oidc_issuer.SIGNING_KEY_AAD))
    oidc_issuer._load_keys.cache_clear()
    yield settings
    oidc_issuer._load_keys.cache_clear()


def _capabilities():
    from api.views.capabilities import list_capabilities
    from rest_framework.test import APIRequestFactory

    return list_capabilities(APIRequestFactory().get("/x/")).data["providers"]


def test_production_offers_a_beta_provider_only_when_the_operator_lists_it(production):
    production.REAL_PROVISIONING_PROVIDERS = frozenset()
    assert {p["id"]: p["available"] for p in _capabilities()} == {"aws": True, "gcp": False, "azure": False, "byo": False}
    production.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp", "azure", "byo"})
    providers = {p["id"]: p for p in _capabilities()}
    assert {k: p["available"] for k, p in providers.items()} == {"aws": True, "gcp": True, "azure": True, "byo": True}
    assert {k: p["status"] for k, p in providers.items()} == {"aws": "ga", "gcp": "beta", "azure": "beta", "byo": "ga"}
    assert providers["gcp"]["onboarding"]["default_trust_mode"] == "web_identity"
    assert providers["azure"]["onboarding"]["default_trust_mode"] == "web_identity"


def test_vm_targets_stay_refused_in_production_even_when_their_provider_is_real(production):
    production.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp", "azure"})
    enabled = {c["id"]: c["enabled"] for p in _capabilities() for c in p["compute"]}
    assert enabled["gce"] is False and enabled["azure_vm"] is False and enabled["ec2"] is False
    assert enabled["gke_autopilot"] and enabled["cloud_run"] and enabled["aks"] and enabled["container_apps"]


def test_gcp_needs_the_issuer_to_be_real(production, monkeypatch):
    from api.services import oidc_issuer

    production.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp", "azure"})
    monkeypatch.delenv("LAUNCHPAD_OIDC_SIGNING_KEYS")
    oidc_issuer._load_keys.cache_clear()
    available = {p["id"]: p["available"] for p in _capabilities()}
    assert available["gcp"] is False, "keyless is GCP's only trust"
    assert available["azure"] is True, "Azure falls back to consent or a client secret"


def test_production_create_follows_the_gate(factory, creator, production):
    production.REAL_PROVISIONING_PROVIDERS = frozenset()
    refused = _create(factory, creator, GCP_BODY)
    assert refused.status_code == 400
    assert "is in Beta" in str(refused.data) and "not yet verified on a real account" in str(refused.data)
    production.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp", "azure"})
    for body in (GCP_BODY, AZURE_BODY):
        created = _create(factory, creator, {**body, "compute_type": "gke_autopilot" if body is GCP_BODY else "aks"})
        assert created.status_code == 201, created.data
        assert created.data["provider_status"] == "beta"
        assert created.data["provider_trust"]["default_mode"] == "web_identity"
    vm = _create(factory, creator, {**GCP_BODY, "name": "vm", "compute_type": "gce"})
    assert vm.status_code == 400 and "not enabled" in str(vm.data)
