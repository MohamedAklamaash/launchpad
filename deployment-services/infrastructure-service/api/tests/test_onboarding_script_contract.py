"""Contract test between the customer-run GCP/Azure onboarding scripts and the onboarding
callback: run the real scripts against stubbed gcloud/az/curl (app_scripts/tests/fake_*.sh),
take the exact JSON body they would POST, and send it to the real callback view."""
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from api.tests import test_multicloud_onboarding_callback as callback_tests
from rest_framework.test import APIRequestFactory

_env = callback_tests._env
producer = callback_tests.producer
_fresh = callback_tests._fresh
_infra = callback_tests._infra

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("producer"),
    pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash"),
]

REPO_ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = REPO_ROOT / "app_scripts"
STUBS = {"gcloud": "fake_gcloud.sh", "az": "fake_az.sh", "curl": "fake_curl.sh"}
GCP_PROJECT = "demo-proj"
AZURE_SUBSCRIPTION = "11111111-2222-3333-4444-555555555555"


def _run_script(tmp_path: Path, script: str, infra, token: str, *args: str, **env: str) -> dict:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, stub in STUBS.items():
        target = bin_dir / name
        shutil.copy(SCRIPTS / "tests" / stub, target)
        target.chmod(target.stat().st_mode | stat.S_IXUSR)
    for state in ("gcloud", "az", "tmp"):
        (tmp_path / state).mkdir(exist_ok=True)
    curl_log = tmp_path / "curl.log"
    curl_log.unlink(missing_ok=True)
    full_env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path / "tmp"),
        "FAKE_GCLOUD_STATE": str(tmp_path / "gcloud"),
        "FAKE_AZ_STATE": str(tmp_path / "az"),
        "FAKE_CURL_LOG": str(curl_log),
        "LAUNCHPAD_RETRY_SLEEP": "0",
        "LAUNCHPAD_INFRA_ID": str(infra.id),
        "LAUNCHPAD_ONBOARDING_TOKEN": token,
        "LAUNCHPAD_CALLBACK_URL": "https://launchpad.example/api/infrastructures/onboarding/callback",
        "LAUNCHPAD_COMPUTE_TYPE": infra.compute_type,
        **env,
    }
    result = subprocess.run(
        ["bash", str(SCRIPTS / script), *args], env=full_env, capture_output=True, text=True, timeout=60, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(curl_log.read_text().strip().splitlines()[-1])


def _post_payload(payload: dict):
    from api.views.infrastructure import infrastructure_onboarding_callback

    request = APIRequestFactory().post("/api/v1/infrastructures/onboarding/callback/", payload, format="json")
    return infrastructure_onboarding_callback(request)


@pytest.mark.parametrize("compute", ["cloud_run", "gke_autopilot"])
def test_the_gcp_script_body_onboards_a_gcp_infrastructure(tmp_path, compute):
    from api.cloud_providers.gcp.policy_data import current_version

    infra, token = _infra("gcp", GCP_PROJECT, compute=compute)
    payload = _run_script(tmp_path, "create_gcp_service_account.sh", infra, token,
                          LAUNCHPAD_EXPECTED_PROJECT_ID=GCP_PROJECT)

    response = _post_payload(payload)

    assert response.status_code in (200, 202), response.data
    infra = _fresh(infra)
    assert infra.is_cloud_authenticated
    assert infra.provider_identity["service_account_email"] == f"launchpad-deployer@{GCP_PROJECT}.iam.gserviceaccount.com"
    assert infra.policy_version == current_version()
    assert infra.provider_credential is None


@pytest.mark.parametrize("compute", ["container_apps", "aks"])
def test_the_azure_script_body_onboards_an_azure_infrastructure_and_seals_the_secret(tmp_path, compute):
    from api.cloud_providers.azure.policy_data import current_version
    from api.services.provider_onboarding import open_provider_credential

    infra, token = _infra("azure", AZURE_SUBSCRIPTION, compute=compute)
    payload = _run_script(tmp_path, "create_azure_service_principal.sh", infra, token,
                          LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID=AZURE_SUBSCRIPTION,
                          LAUNCHPAD_RESOURCE_GROUP="launchpad-demo")
    secret = payload["credentials"]["client_secret"]

    response = _post_payload(payload)

    assert response.status_code in (200, 202), response.data
    assert secret not in json.dumps(response.data)
    infra = _fresh(infra)
    assert infra.is_cloud_authenticated
    assert infra.provider_identity["resource_group"] == "launchpad-demo"
    assert infra.policy_version == current_version()
    assert infra.provider_credential.startswith("enc:v1:") and secret not in infra.provider_credential
    assert open_provider_credential(infra.provider_credential) == secret


@pytest.mark.parametrize("provider,script,code,compute,env", [
    ("gcp", "create_gcp_service_account.sh", GCP_PROJECT, "cloud_run", {"LAUNCHPAD_PROJECT_ID": GCP_PROJECT}),
    ("azure", "create_azure_service_principal.sh", AZURE_SUBSCRIPTION, "container_apps",
     {"LAUNCHPAD_SUBSCRIPTION_ID": AZURE_SUBSCRIPTION}),
])
def test_mock_script_runs_onboard_demo_infrastructures_on_a_demo_deployment(
    tmp_path, monkeypatch, provider, script, code, compute, env,
):
    demo, demo_token = _infra(provider, code, compute=compute, is_mock=True)
    payload = _run_script(tmp_path, script, demo, demo_token, "--mock", **env)
    assert payload["mock"] is True
    assert "credentials" not in payload

    assert _post_payload(payload).data["code"] == "mock_script_rejected"

    monkeypatch.setattr("api.views.aws_availability.is_dev_mode", lambda _mode: True)
    response = _post_payload(payload)
    assert response.status_code in (200, 202), response.data
    assert _fresh(demo).is_cloud_authenticated
