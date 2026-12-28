"""api/cloud_providers/endpoints.py: real hosts by default, one local emulator per provider on demand,
never a stray host, and the runtime-operation templates render through the same seam."""
import json

import pytest
from api.cloud_providers import endpoints
from api.cloud_providers.azure import credentials, state_backend
from api.cloud_providers.gcp import federation


def test_defaults_are_the_real_hosts(monkeypatch):
    monkeypatch.delenv("CLOUD_API_ENDPOINT_URL_GCP", raising=False)
    monkeypatch.delenv("CLOUD_API_ENDPOINT_URL_AZURE", raising=False)
    assert federation.sts_url() == "https://sts.googleapis.com/v1/token"
    assert federation.iam_credentials_url() == "https://iamcredentials.googleapis.com/v1"
    assert endpoints.url("gcp", "run_regional", region="us-central1") == "https://us-central1-run.googleapis.com"
    assert state_backend.ARM() == "https://management.azure.com"
    assert credentials.token_url("t1") == "https://login.microsoftonline.com/t1/oauth2/v2.0/token"
    assert endpoints.overridden_providers() == []


def test_an_override_serves_every_service_of_that_provider_under_one_base(monkeypatch):
    monkeypatch.setenv("CLOUD_API_ENDPOINT_URL_GCP", "http://127.0.0.1:8601/")
    assert federation.sts_url() == "http://127.0.0.1:8601/sts/v1/token"
    assert endpoints.url("gcp", "run_regional", region="us-central1") == "http://127.0.0.1:8601/run_regional"
    assert state_backend.ARM() == "https://management.azure.com", "the other provider is untouched"
    assert endpoints.overridden_providers() == ["gcp"]


@pytest.mark.parametrize("value", ["http://169.254.169.254", "http://example.com", "ftp://x", "management.azure.com"])
def test_an_override_must_be_loopback_or_https(monkeypatch, value):
    monkeypatch.setenv("CLOUD_API_ENDPOINT_URL_AZURE", value)
    with pytest.raises(endpoints.EndpointError):
        state_backend.ARM()


def test_unknown_services_are_refused():
    with pytest.raises(endpoints.EndpointError):
        endpoints.url("gcp", "bigquery")


def test_every_runtime_operation_url_renders_from_a_context_base_not_a_literal_host():
    """A literal googleapis.com / azure.com host in a template would bypass the seam (and any emulator)."""
    for provider in ("gcp", "azure"):
        path = endpoints.PROVIDERS_DIR / provider / "runtime_operations.json"
        for name, spec in json.loads(path.read_text()).items():
            if name.startswith(("_", "$")):
                continue
            for step in spec["steps"]:
                url = step["url"]
                assert url.startswith(("{", "https://{registry}")), (provider, name, url)
