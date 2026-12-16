"""Internal cluster-access broker: application-service gets a short-lived Kubernetes bearer for a
GKE/AKS cluster without ever holding the provider credential. Mock-verified: ARM and AAD are
faked; never run against a real subscription."""
import base64
import os
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml
from api.cloud_providers.azure import cluster_access as ca_mod
from api.views.infrastructure_internal import infrastructure_cluster_access
from rest_framework.test import APIRequestFactory

pytestmark = pytest.mark.django_db
factory = APIRequestFactory()

SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
TENANT = "11111111-2222-4333-8444-555555555555"
CLIENT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SECRET = "azure-client-secret-never-logged-~42"
RG = "launchpad-acme"
CLUSTER = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{RG}/providers/Microsoft.ContainerService/managedClusters/lp-abc"
CA = base64.b64encode(b"-----BEGIN CERTIFICATE-----\nfake\n-----END CERTIFICATE-----\n").decode()


@pytest.fixture(autouse=True)
def _keys(monkeypatch, settings):
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp", "azure"})


def _infra(provider="azure", compute="aks", cluster=CLUSTER, is_mock=False):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.services.provider_onboarding import seal_provider_credential

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    identity = (
        {"tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": CLIENT, "resource_group": RG}
        if provider == "azure" else
        {"project_id": "acme-prod-123", "service_account_email": "launchpad-deployer@acme-prod-123.iam.gserviceaccount.com"}
    )
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider=provider, compute_type=compute,
        max_cpu=4, max_memory=8, code=SUBSCRIPTION if provider == "azure" else "acme-prod-123",
        region="westeurope", provider_identity=identity, organization_id=uuid.uuid4(), is_cloud_authenticated=True,
    )
    Infrastructure.objects.filter(id=infra.id).update(
        provider_credential=seal_provider_credential(SECRET) if provider == "azure" else None, is_mock=is_mock,
    )
    infra.refresh_from_db()
    Environment.objects.create(infrastructure=infra, status="ACTIVE", cluster_arn=cluster)
    return infra


class FakeAzure:
    def __init__(self, credential_status=200, token_status=200, server="https://lp-abc.hcp.westeurope.azmk8s.io:443"):
        self.credential_status = credential_status
        self.token_status = token_status
        self.server = server
        self.scopes = []
        self.posts = []

    def post(self, url, data=None, params=None, headers=None, timeout=None):
        self.posts.append(url)
        if url.startswith("https://login.microsoftonline.com/"):
            assert data["client_secret"] == SECRET
            self.scopes.append(data["scope"])
            return SimpleNamespace(status_code=self.token_status,
                                   json=lambda: {"access_token": f"tok-{len(self.scopes)}", "expires_in": 3599})
        assert url == f"https://management.azure.com{CLUSTER}/listClusterUserCredential"
        assert headers["Authorization"] == "Bearer tok-1"
        kubeconfig = yaml.safe_dump({
            "clusters": [{"name": "lp-abc", "cluster": {"server": self.server, "certificate-authority-data": CA}}],
            "users": [{"name": "clusterUser", "user": {"token": "ignored-user-token"}}],
        })
        body = {"kubeconfigs": [{"name": "clusterUser", "value": base64.b64encode(kubeconfig.encode()).decode()}]}
        return SimpleNamespace(status_code=self.credential_status, json=lambda: body)


def _get(infra, fake=None):
    request = factory.get("/api/v1/internal/infrastructures/cluster-access/", {"infrastructure_id": str(infra.id)})
    with patch.object(ca_mod, "requests", fake or FakeAzure()):
        return infrastructure_cluster_access(request)


def test_aks_access_returns_server_ca_and_the_aks_scoped_bearer_only():
    fake = FakeAzure()
    response = _get(_infra(), fake)
    assert response.status_code == 200, response.data
    assert set(response.data) == {"endpoint", "ca_data", "token", "expires_at"}
    assert response.data["endpoint"] == "https://lp-abc.hcp.westeurope.azmk8s.io:443"
    assert response.data["ca_data"] == CA
    assert response.data["token"] == "tok-2"
    assert fake.scopes == ["https://management.azure.com/.default", "6dae42f8-4368-4678-94ff-3960e28e3630/.default"]
    assert SECRET not in repr(response.data) and "ignored-user-token" not in repr(response.data)
    assert response["Cache-Control"] == "no-store"


def test_cluster_outside_the_scripted_resource_group_is_refused_before_any_call():
    fake = FakeAzure()
    other = CLUSTER.replace(f"/resourceGroups/{RG}/", "/resourceGroups/someone-else/")
    response = _get(_infra(cluster=other), fake)
    assert response.status_code == 409
    assert "not inside the subscription and resource group" in response.data["error"]
    assert fake.posts == []


@pytest.mark.parametrize("fake,expected", [
    (FakeAzure(token_status=401), "Azure sign-in for the Launchpad service principal failed (HTTP 401)"),
    (FakeAzure(credential_status=403), "Reading the cluster's user credential failed (HTTP 403)"),
    (FakeAzure(server="http://plaintext.example"), "The cluster's user credential could not be read"),
])
def test_failures_are_named_and_never_carry_the_secret(fake, expected):
    response = _get(_infra(), fake)
    assert response.status_code == 409
    assert response.data["error"] == expected
    assert SECRET not in repr(response.data)


def test_gcp_connected_before_keyless_access_is_refused_with_a_rerun_message():
    response = _get(_infra("gcp", "gke_autopilot", cluster="projects/acme-prod-123/locations/us-central1/clusters/lp-x"))
    assert response.status_code == 409
    assert "before keyless access" in response.data["error"]


def test_flag_off_refuses(settings):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    fake = FakeAzure()
    response = _get(_infra(), fake)
    assert response.status_code == 409
    assert fake.posts == []


@pytest.mark.parametrize("kwargs", [
    {"is_mock": True},
    {"compute": "container_apps"},
])
def test_mock_and_non_kubernetes_infrastructures_are_not_found(kwargs):
    assert _get(_infra(**kwargs)).status_code == 404


def test_aws_is_not_found():
    from api.models.infrastructure import Infrastructure

    infra = _infra()
    Infrastructure.objects.filter(id=infra.id).update(cloud_provider="aws", compute_type="eks")
    assert _get(infra).status_code == 404


def test_no_cluster_yet():
    response = _get(_infra(cluster=None))
    assert response.status_code == 409
    assert response.data["error"] == "This infrastructure has no Kubernetes cluster yet"


def test_endpoint_needs_the_internal_token(settings):
    from pathlib import Path

    from shared.middleware.internal_auth import InternalAuthMiddleware

    path = "/api/v1/internal/infrastructures/cluster-access/"
    assert path not in (Path(__file__).resolve().parents[2] / "core" / "settings.py").read_text()
    settings.INTERNAL_AUTH_TOKEN = "internal-secret"
    settings.INTERNAL_AUTH_EXEMPT_PATHS = ["/health"]
    settings.INTERNAL_AUTH_EXEMPT_PREFIXES = []
    middleware = InternalAuthMiddleware(lambda request: SimpleNamespace(status_code=200))
    assert middleware(factory.get(path)).status_code == 401
    assert middleware(factory.get(path, HTTP_X_INTERNAL_TOKEN="wrong")).status_code == 401
    assert middleware(factory.get(path, HTTP_X_INTERNAL_TOKEN="internal-secret")).status_code == 200


def test_messages_survive_log_redaction():
    from api.services.log_redaction import redact_provisioning_text

    for text in ("The cluster is not inside the subscription and resource group Launchpad was connected to",
                 "Reading the cluster's user credential failed (HTTP 403)",
                 "This infrastructure has no Kubernetes cluster yet"):
        assert redact_provisioning_text(text).text == text
