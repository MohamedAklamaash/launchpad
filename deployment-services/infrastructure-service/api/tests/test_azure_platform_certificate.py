"""Launchpad's multi-tenant Azure app: certificate loading, the client assertion, and the
consent trust mode's credentials. Mock-verified: the Entra token endpoint is a stub."""
import base64
import datetime
import hashlib
import io
import os
import uuid
from types import SimpleNamespace

import jwt
import pytest
from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.cloud_providers.azure import cluster_access, platform_identity, state_backend
from api.cloud_providers.azure.credentials import ASSERTION_TYPE, token_form
from api.cloud_providers.registry import ADAPTERS
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from django.core.management import call_command
from shared.crypto.github_token import seal

pytestmark = pytest.mark.django_db

SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
TENANT = "11111111-2222-4333-8444-555555555555"
PLATFORM_APP = "abcdabcd-1234-4321-8888-0123456789ab"
CUSTOMER_APP = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SECRET = "azure-client-secret-never-logged-~42"


def _pem(key=None, cert_key=None):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert_key = cert_key or key
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "launchpad-platform")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(cert_key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=30)).sign(cert_key, hashes.SHA256())
    )
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
    return key_pem + cert.public_bytes(serialization.Encoding.PEM).decode(), cert


PEM, CERT = _pem()


@pytest.fixture(autouse=True)
def _keys(monkeypatch, settings):
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.delenv("AZURE_PLATFORM_CLIENT_ID", raising=False)
    monkeypatch.delenv("AZURE_PLATFORM_CERTIFICATE", raising=False)
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()


def _sealed(pem=PEM):
    from api.services.provider_onboarding import _credential_keys

    return seal(pem, _credential_keys(), aad=platform_identity.PLATFORM_CERTIFICATE_AAD)


@pytest.fixture
def platform_app(monkeypatch):
    monkeypatch.setenv("AZURE_PLATFORM_CLIENT_ID", PLATFORM_APP)
    monkeypatch.setenv("AZURE_PLATFORM_CERTIFICATE", _sealed())


def _infra(trust_mode=None, credential=None):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.services.provider_onboarding import seal_provider_credential

    identity = {"tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "resource_group": "launchpad-acme",
                "client_id": PLATFORM_APP if trust_mode == "consent" else CUSTOMER_APP}
    if trust_mode:
        identity["trust_mode"] = trust_mode
    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="azure", compute_type="aks",
        code=SUBSCRIPTION, region="westeurope", provider_identity=identity,
        organization_id=uuid.uuid4(), is_cloud_authenticated=True,
    )
    if credential:
        Infrastructure.objects.filter(id=infra.id).update(provider_credential=seal_provider_credential(credential))
        infra.refresh_from_db()
    Environment.objects.create(infrastructure=infra, status="PENDING")
    return infra


class FakeEntra:
    def __init__(self, status=200):
        self.status = status
        self.requests = []

    def post(self, url, data, timeout):
        self.requests.append((url, data))
        return SimpleNamespace(status_code=self.status, json=lambda: {"access_token": "tok", "expires_in": 3599})


def test_unconfigured_means_consent_is_unavailable_and_says_why():
    assert platform_identity.configured() is False
    with pytest.raises(platform_identity.PlatformIdentityError, match="not configured"):
        platform_identity.certificate()


def test_sealed_pem_loads_and_a_plaintext_pem_is_refused(platform_app, monkeypatch):
    loaded = platform_identity.certificate()
    assert loaded.certificate == CERT
    monkeypatch.setenv("AZURE_PLATFORM_CERTIFICATE", PEM)
    with pytest.raises(platform_identity.PlatformIdentityError, match="sealed value"):
        platform_identity.certificate()


def test_a_certificate_sealed_for_another_purpose_does_not_open(platform_app, monkeypatch):
    from api.services.provider_onboarding import seal_provider_credential

    monkeypatch.setenv("AZURE_PLATFORM_CERTIFICATE", seal_provider_credential(PEM))
    with pytest.raises(platform_identity.PlatformIdentityError, match="could not be unsealed") as e:
        platform_identity.certificate()
    assert "PRIVATE KEY" not in str(e.value)


def test_file_reference_must_be_private(platform_app, monkeypatch, tmp_path):
    path = tmp_path / "platform.pem"
    path.write_text(PEM)
    path.chmod(0o644)
    monkeypatch.setenv("AZURE_PLATFORM_CERTIFICATE", f"file:{path}")
    with pytest.raises(platform_identity.PlatformIdentityError, match="group or others"):
        platform_identity.certificate()
    path.chmod(0o600)
    assert platform_identity.certificate().certificate == CERT


@pytest.mark.parametrize("pem, error", [
    ("not a pem", "not a PEM"),
    (_pem(cert_key=rsa.generate_private_key(public_exponent=65537, key_size=2048))[0], "does not match"),
], ids=["not-a-pem", "key-mismatch"])
def test_bad_pems_are_refused(pem, error):
    with pytest.raises(platform_identity.PlatformIdentityError, match=error):
        platform_identity.parse_pem(pem)


def test_non_rsa_keys_are_refused():
    key = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(platform_identity.PlatformIdentityError, match="RSA"):
        platform_identity.parse_pem(_pem(key=key)[0])


def test_client_id_must_be_a_guid(monkeypatch):
    monkeypatch.setenv("AZURE_PLATFORM_CLIENT_ID", "launchpad")
    with pytest.raises(platform_identity.PlatformIdentityError, match="GUID"):
        platform_identity.client_id()


def test_seal_command_prints_only_the_sealed_value(monkeypatch):
    out = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO(PEM))
    call_command("seal_azure_platform_certificate", stdout=out)
    sealed = out.getvalue().strip()
    assert sealed.startswith("enc:v1:") and "PRIVATE KEY" not in sealed
    monkeypatch.setenv("AZURE_PLATFORM_CLIENT_ID", PLATFORM_APP)
    monkeypatch.setenv("AZURE_PLATFORM_CERTIFICATE", sealed)
    assert platform_identity.certificate().certificate == CERT


def test_consent_credentials_carry_a_tenant_bound_assertion_never_the_key(platform_app):
    credentials = ADAPTERS["azure"].provisioning_credentials(_infra("consent"))
    assert credentials["ARM_CLIENT_ID"] == PLATFORM_APP and credentials["ARM_USE_OIDC"] == "true"
    assert credentials["ARM_TENANT_ID"] == TENANT and credentials["ARM_SUBSCRIPTION_ID"] == SUBSCRIPTION
    assert "ARM_CLIENT_SECRET" not in credentials and "ARM_CLIENT_CERTIFICATE" not in credentials
    flat = str(credentials)
    assert "PRIVATE KEY" not in flat and PEM.split("-----")[2].strip()[:40] not in flat
    claims = jwt.decode(credentials["ARM_OIDC_TOKEN"], CERT.public_key(), algorithms=["RS256"],
                        audience=f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token")
    assert claims["exp"] - claims["iat"] <= 3600


def test_the_flag_is_not_treated_as_a_secret_by_log_redaction():
    assert ADAPTERS["azure"].non_secret_env == frozenset({"ARM_USE_OIDC", "ARM_OIDC_REQUEST_URL"})


def test_consent_without_the_platform_app_refuses_honestly():
    from api.services.provisioning_messages import AZURE_NO_PLATFORM_APP

    with pytest.raises(ProvisioningUnavailable, match="AZURE_PLATFORM_CLIENT_ID"):
        ADAPTERS["azure"].provisioning_credentials(_infra("consent"))
    assert "AZURE_PLATFORM_CERTIFICATE" in AZURE_NO_PLATFORM_APP


@pytest.mark.parametrize("trust_mode", [None, "client_secret", "unknown"])
def test_legacy_rows_keep_the_sealed_client_secret(trust_mode, platform_app):
    credentials = ADAPTERS["azure"].provisioning_credentials(_infra(trust_mode, credential=SECRET))
    assert credentials["ARM_CLIENT_SECRET"] == SECRET and credentials["ARM_CLIENT_ID"] == CUSTOMER_APP
    assert "ARM_OIDC_TOKEN" not in credentials


def test_token_request_signs_an_assertion_for_the_customer_tenant(platform_app):
    credentials = ADAPTERS["azure"].provisioning_credentials(_infra("consent"))
    entra = FakeEntra()
    assert cluster_access.token_for_audience(credentials, "arm", session=entra) == "tok"
    (url, form), = entra.requests
    assert url == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    assert "client_secret" not in form
    assert form["client_assertion_type"] == ASSERTION_TYPE and form["client_id"] == PLATFORM_APP
    header = jwt.get_unverified_header(form["client_assertion"])
    expected_x5t = base64.urlsafe_b64encode(
        hashlib.sha1(CERT.public_bytes(serialization.Encoding.DER)).digest()
    ).rstrip(b"=").decode()
    assert header["alg"] == "RS256" and header["x5t"] == expected_x5t
    claims = jwt.decode(form["client_assertion"], CERT.public_key(), algorithms=["RS256"], audience=url)
    assert claims["iss"] == claims["sub"] == PLATFORM_APP
    assert claims["exp"] - claims["iat"] <= 3600 and claims["jti"]


def test_each_assertion_is_fresh(platform_app):
    infra = _infra("consent")
    first, second = (token_form(ADAPTERS["azure"].provisioning_credentials(infra), "s")["client_assertion"]
                     for _ in range(2))
    assert jwt.decode(first, options={"verify_signature": False})["jti"] != \
        jwt.decode(second, options={"verify_signature": False})["jti"]


def test_state_backend_signs_in_with_the_certificate(platform_app):
    credentials = ADAPTERS["azure"].provisioning_credentials(_infra("consent"))
    entra = FakeEntra(status=401)
    with pytest.raises(state_backend.StateBackendError) as e:
        state_backend.arm_token(credentials, session=entra)
    (_, form), = entra.requests
    assert "client_assertion" in form and "client_secret" not in form
    assert credentials["ARM_OIDC_TOKEN"] not in str(e.value)


def test_secret_mode_token_form_is_unchanged():
    form = token_form({"ARM_TENANT_ID": TENANT, "ARM_CLIENT_ID": CUSTOMER_APP, "ARM_CLIENT_SECRET": SECRET}, "s")
    assert form == {"grant_type": "client_credentials", "client_id": CUSTOMER_APP, "scope": "s", "client_secret": SECRET}
