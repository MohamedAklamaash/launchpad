"""Exit export and evidence pack for GCP and Azure infrastructures (api/services/exit_render.py):
what was created in the customer's project/subscription, how to revoke access, the data export,
honest Preview/demo wording, no secret in any file, and the AWS owner-only + re-auth rules."""
import json
import re
import time
import uuid
import zipfile
from io import BytesIO
from unittest.mock import patch

import pytest
from api.tests.test_exit_export import (
    _fake_redis,  # noqa: F401  (autouse rate-budget fake)
)
from rest_framework.test import APIRequestFactory, force_authenticate
from shared.utils.jwt import JWTUser

pytestmark = pytest.mark.django_db

PROJECT = "acme-prod-123"
SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
TENANT = "11111111-2222-4333-8444-555555555555"
CLIENT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SEALED = "enc:v1:abcd1234:SEALED-CLIENT-SECRET-BLOB"
ENV_SECRET = "SEEDED-ENV-SECRET-VALUE"

CASES = {
    "gcp-cloud_run": ("gcp", "cloud_run", PROJECT, {
        "project_id": PROJECT, "service_account_email": f"launchpad-deployer@{PROJECT}.iam.gserviceaccount.com"}),
    "gcp-gke_autopilot": ("gcp", "gke_autopilot", PROJECT, {
        "project_id": PROJECT, "service_account_email": f"launchpad-deployer@{PROJECT}.iam.gserviceaccount.com"}),
    "azure-container_apps": ("azure", "container_apps", SUBSCRIPTION, {
        "tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": CLIENT, "resource_group": "launchpad-acme"}),
    "azure-aks": ("azure", "aks", SUBSCRIPTION, {
        "tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": CLIENT, "resource_group": "launchpad-acme"}),
}
AWS_ONLY = ("arn:aws", "ExternalId", "CloudTrail", "ECS", "ECR", "aws iam", "AssumeRole", "FARGATE")


def _user():
    from api.models.user import User

    return User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="t", role="super_admin")


def _infra(case, *, owner=None, is_mock=True, identity=None, code=None):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure

    provider, compute, default_code, default_identity = CASES[case]
    infra = Infrastructure.objects.create(
        user=owner or _user(), name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider=provider, compute_type=compute,
        max_cpu=4, max_memory=8, code=code or default_code,
        region="europe-west1" if provider == "gcp" else "westeurope",
        provider_identity=identity if identity is not None else default_identity, is_cloud_authenticated=True,
        dns_label=uuid.uuid4().hex[:16], policy_version=1,
    )
    Infrastructure.objects.filter(id=infra.id).update(is_mock=is_mock, provider_credential=SEALED)
    infra.refresh_from_db()
    Environment.objects.create(infrastructure=infra, status="ACTIVE", vpc_id="net-1", cluster_arn="cluster-1",
                               ecr_repository_url="registry-1", alb_dns="app.example.test")
    return infra


def _inventory(compute):
    key = "k8s_manifest_json" if compute in ("gke_autopilot", "aks") else "container_spec_json"
    app_id = str(uuid.uuid4())
    return {"apps": [{
        "id": app_id, "name": "my-app", "slug": "my-app", "repo_url": "https://github.com/acme/my-app",
        "branch": "main", "dockerfile_path": "Dockerfile", "build_context": "",
        "webhook_url": f"https://launchpad.example/api/webhooks/github/{app_id}",
        "task_definition_json": None, "k8s_manifest_json": None, "container_spec_json": None,
        key: json.dumps({"env": [{"name": "DATABASE_URL", "value": "<redacted>"}]}),
    }]}


def _archive(infra):
    from api.models.environment import Environment
    from api.services.exit_export import build_archive

    data = build_archive(infra, Environment.objects.get(infrastructure=infra), _inventory(infra.compute_type))
    with zipfile.ZipFile(BytesIO(data)) as zf:
        return {name: zf.read(name).decode() for name in zf.namelist()}


def _evidence(infra):
    from api.services.evidence_pack import build_evidence_pack

    with zipfile.ZipFile(BytesIO(build_evidence_pack(infra))) as zf:
        return {name: zf.read(name).decode() for name in zf.namelist()}


def _unfilled(text):
    return re.findall(r"\{[a-z_]+\}", text)


@pytest.mark.parametrize("case", list(CASES))
def test_exit_archive_documents_the_customers_own_cloud(case):
    _, compute, code, _ = CASES[case]
    files = _archive(_infra(case))

    for name in ("README.md", "REVOCATION.md", "terraform/main.tf", "terraform/backend.hcl", "build/env.example"):
        assert name in files, name
    assert any(n.startswith("terraform/modules/") for n in files)
    spec = "k8s-manifest.json" if compute in ("gke_autopilot", "aks") else "container-spec.json"
    assert any(n.endswith(spec) for n in files)
    assert not any(n.endswith("task-definition.json") for n in files)

    readme, revocation = files["README.md"], files["REVOCATION.md"]
    assert code in readme and "demo deployment" in readme and "Preview" in readme
    assert "GITHUB_TOKEN=<redacted>" in files["build/env.example"]
    for text in (readme, revocation):
        assert not _unfilled(text), _unfilled(text)
        for word in AWS_ONLY:
            assert word not in text, f"{case}: AWS-only term {word!r}"


def test_gcp_revocation_names_its_service_accounts_and_roles():
    revocation = _archive(_infra("gcp-cloud_run"))["REVOCATION.md"]
    assert f"gcloud iam service-accounts delete launchpad-deployer@{PROJECT}.iam.gserviceaccount.com" in revocation
    assert f"gcloud iam service-accounts delete launchpad-runtime@{PROJECT}.iam.gserviceaccount.com" in revocation
    readme = _archive(_infra("gcp-cloud_run", code="acme-other-456", identity={}))["README.md"]
    assert "`roles/run.admin`" in readme and "`roles/container.admin`" not in readme


def test_azure_revocation_deletes_its_app_and_role_at_the_scripted_scope():
    revocation = _archive(_infra("azure-aks"))["REVOCATION.md"]
    scope = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/launchpad-acme"
    assert f"az ad app delete --id {CLIENT}" in revocation
    assert f'az role definition delete --name "Launchpad Deployer launchpad-acme {SUBSCRIPTION[:8]}" --scope {scope}' in revocation


def test_shared_access_is_called_out_only_for_infras_on_the_same_grant():
    owner = _user()
    gcp = _infra("gcp-cloud_run", owner=owner)
    assert "share this access" not in _archive(gcp)["REVOCATION.md"]
    _infra("gcp-gke_autopilot", owner=owner)
    assert "**1 other Launchpad infrastructure(s) share this access.**" in _archive(gcp)["REVOCATION.md"]

    azure = _infra("azure-aks", owner=owner)
    other_rg = {**CASES["azure-aks"][3], "resource_group": "launchpad-elsewhere"}
    _infra("azure-container_apps", owner=owner, identity=other_rg)
    assert "share this access" not in _archive(azure)["REVOCATION.md"]


@pytest.mark.parametrize("case", list(CASES))
def test_no_secret_in_any_exit_or_evidence_file(case):
    infra = _infra(case)
    for files in (_archive(infra), _evidence(infra)):
        blob = "\n".join(files.values())
        assert SEALED not in blob and "enc:v1:" not in blob and ENV_SECRET not in blob


@pytest.mark.parametrize("case", list(CASES))
def test_evidence_pack_is_rendered_from_the_providers_policy_data(case):
    from api.cloud_providers.registry import adapter_for

    infra = _infra(case)
    files = _evidence(infra)
    adapter = adapter_for(infra.cloud_provider)
    assert set(files) == {"EVIDENCE.md", "manifest.json", "policy.expected.json", "binding.json", "drift.json"}
    assert files["policy.expected.json"] == adapter.policy_module().document_json(infra.compute_type)
    manifest = json.loads(files["manifest.json"])
    assert manifest["policy_version"]["current"] == adapter.current_policy_version()
    assert manifest["terraform_modules"]["applied_for_compute_type"]
    assert json.loads(files["drift.json"])["available"] is False
    evidence = files["EVIDENCE.md"]
    assert "not checked" in evidence and "Preview" in evidence and not _unfilled(evidence)
    for line in adapter.policy_module().load()["cannot"]:
        assert line in evidence
    for word in AWS_ONLY:
        assert word not in evidence


def test_a_real_infrastructure_is_not_labelled_as_demo():
    files = _archive(_infra("azure-aks", is_mock=False))
    assert "demo deployment" not in files["README.md"]
    assert "Preview" in files["README.md"]


def test_azure_without_a_resource_group_still_exports_and_says_why_terraform_is_missing():
    files = _archive(_infra("azure-aks", identity={"tenant_id": TENANT, "subscription_id": SUBSCRIPTION,
                                                   "client_id": CLIENT}))
    assert "terraform/main.tf" not in files
    assert "could not be rendered" in files["README.md"]


# ── views: same owner-only + re-auth rules as AWS ────────────────────────────

def _jwt(user, auth_time=None):
    return JWTUser(sub=str(user.id), **({"auth_time": auth_time} if auth_time else {}))


def _export(user, infra):
    from api.views.exit_export import exit_export

    request = APIRequestFactory().get(f"/api/v1/infrastructures/{infra.id}/exit-export/")
    force_authenticate(request, user=user)
    return exit_export(request, infra_id=str(infra.id))


def _evidence_view(user, infra):
    from api.views.evidence_pack import evidence_pack

    request = APIRequestFactory().get(f"/api/v1/infrastructures/{infra.id}/evidence-pack/")
    force_authenticate(request, user=user)
    return evidence_pack(request, infra_id=str(infra.id))


@pytest.mark.parametrize("case", ["gcp-cloud_run", "azure-aks"])
def test_views_keep_owner_only_and_reauth(case):
    owner = _user()
    infra = _infra(case, owner=owner)
    invited = _user()
    infra.invited_users.add(invited)

    assert _export(_jwt(invited, int(time.time())), infra).status_code == 403
    assert _export(_jwt(_user(), int(time.time())), infra).status_code == 404
    stale = _export(_jwt(owner, int(time.time()) - 3600), infra)
    assert stale.status_code == 401 and stale.data["code"] == "reauth_required"
    with patch("api.services.exit_export.ExitExportService.fetch_app_inventory",
               return_value=_inventory(infra.compute_type)):
        ok = _export(_jwt(owner, int(time.time())), infra)
    assert ok.status_code == 200 and ok["Content-Type"] == "application/zip"

    assert _evidence_view(_jwt(invited), infra).status_code == 403
    assert _evidence_view(_jwt(owner), infra).status_code == 200
