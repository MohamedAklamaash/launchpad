"""Launchpad's OIDC issuer: key loading, the JWKS and discovery endpoints, and minted tokens.

Verification here plays the relying party (AWS STS): it fetches the JWKS from the endpoint and
checks the token the way STS does (signature by kid, iss, aud, exp). STS itself is a stub.
"""
import base64
import importlib.util
import json
import os
import re
import time
from pathlib import Path

import jwt
import pytest
from api.services import oidc_issuer
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.urls import include, path
from shared.crypto.github_token import open_token, seal

urlpatterns = [path("api/v1/", include("api.routes"))]
pytestmark = pytest.mark.urls(__name__)

ISSUER = "https://launchpad1.aklamaash.me"
AUDIENCE = "sts.amazonaws.com"
SUBJECT = "infra:0b0c6a3e-5d7f-4a0e-9e3c-1f2a3b4c5d6e"
REPO = Path(__file__).resolve().parents[4]
PRIVATE_FIELDS = {"d", "p", "q", "dp", "dq", "qi", "oth", "k"}


def _pem(bits=2048):
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


PEM_A, PEM_B = _pem(), _pem()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.delenv("LAUNCHPAD_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("LAUNCHPAD_OIDC_SIGNING_KEYS", raising=False)
    oidc_issuer._load_keys.cache_clear()
    yield
    oidc_issuer._load_keys.cache_clear()


def _sealed(pem):
    from api.services.provider_onboarding import _credential_keys

    return seal(pem, _credential_keys(), aad=oidc_issuer.SIGNING_KEY_AAD)


@pytest.fixture
def issuer(monkeypatch):
    def configure(*pems):
        monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
        monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", ",".join(_sealed(p) for p in pems))
    configure(PEM_A)
    return configure


def _verify(token, jwks_body, audience=AUDIENCE, now=None):
    """What STS does with a web identity token: pick the key by kid, check signature and claims."""
    header = jwt.get_unverified_header(token)
    keys = {k["kid"]: k for k in jwks_body["keys"]}
    if header.get("kid") not in keys:
        raise jwt.InvalidTokenError("unknown kid")
    key = jwt.PyJWK(keys[header["kid"]]).key
    options = {"require": ["iss", "aud", "sub", "iat", "exp"]}
    if now is not None:
        options["verify_exp"] = False
    claims = jwt.decode(token, key, algorithms=["RS256"], audience=audience, issuer=ISSUER, options=options)
    if now is not None and now >= claims["exp"]:
        raise jwt.ExpiredSignatureError("expired")
    return claims


def _jwks_via_endpoint():
    response = Client().get("/api/v1/oidc/jwks/")
    assert response.status_code == 200
    return response.json()


# --- endpoints -----------------------------------------------------------------------------

def test_endpoints_are_404_when_the_issuer_is_off():
    for url in ("/api/v1/oidc/openid-configuration/", "/api/v1/oidc/jwks/"):
        response = Client().get(url)
        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"


def test_discovery_document_names_the_exact_issuer_and_jwks_uri(issuer):
    response = Client().get("/api/v1/oidc/openid-configuration/")
    assert response.status_code == 200
    body = response.json()
    assert body["issuer"] == ISSUER
    assert body["jwks_uri"] == f"{ISSUER}/.well-known/jwks.json"
    assert body["id_token_signing_alg_values_supported"] == ["RS256"]
    assert body["response_types_supported"] == ["id_token"]
    assert body["subject_types_supported"] == ["public"]
    assert {"iss", "aud", "iat"} <= set(body["claims_supported"])
    assert response["Cache-Control"] == f"public, max-age={oidc_issuer.CACHE_MAX_AGE_SECONDS}"
    assert "no-cache" not in response["Cache-Control"]


def test_jwks_publishes_public_rsa_parameters_only(issuer):
    issuer(PEM_A, PEM_B)
    body = _jwks_via_endpoint()
    assert len(body["keys"]) == 2
    for key in body["keys"]:
        assert set(key) == {"kty", "use", "alg", "kid", "n", "e"}
        assert not PRIVATE_FIELDS & set(key)
        assert key["kty"] == "RSA" and key["alg"] == "RS256" and key["use"] == "sig"
    raw = json.dumps(body)
    assert "PRIVATE KEY" not in raw and "enc:v1" not in raw


def test_endpoints_only_answer_get(issuer):
    assert Client().post("/api/v1/oidc/jwks/").status_code == 405


def test_misconfigured_issuer_answers_503_without_detail(monkeypatch):
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", "enc:v1:deadbeef:not-a-real-seal")
    response = Client().get("/api/v1/oidc/jwks/")
    assert response.status_code == 503
    assert response.json() == {"error": "Issuer unavailable"}
    assert response["Cache-Control"] == "no-store"


def test_no_public_route_returns_a_token(issuer):
    """Minting is internal-only: neither public endpoint ever carries a signed token."""
    for url in ("/api/v1/oidc/openid-configuration/", "/api/v1/oidc/jwks/"):
        body = Client().get(url).content.decode()
        assert not re.search(r"eyJ[\w-]+\.[\w-]+\.[\w-]+", body)


def test_endpoints_are_exempt_from_jwt_and_internal_auth():
    from shared.middleware.authentication import EXEMPT_EXACT_PATHS

    settings_text = (Path(__file__).resolve().parents[2] / "core" / "settings.py").read_text()
    for url in ("/api/v1/oidc/openid-configuration/", "/api/v1/oidc/jwks/"):
        assert url in EXEMPT_EXACT_PATHS
        assert f'"{url}"' in settings_text.split("INTERNAL_AUTH_EXEMPT_PATHS = [", 1)[1].split("]", 1)[0]


# --- minting and verification --------------------------------------------------------------

def test_minted_token_verifies_against_the_published_jwks(issuer):
    minted = oidc_issuer.mint(SUBJECT, AUDIENCE)
    claims = _verify(minted.token, _jwks_via_endpoint())
    assert claims["iss"] == ISSUER and claims["sub"] == SUBJECT and claims["aud"] == AUDIENCE
    assert claims["exp"] - claims["iat"] == oidc_issuer.TOKEN_TTL_SECONDS == 300
    assert claims["nbf"] == claims["iat"]
    assert minted.expires_at == claims["exp"]
    header = jwt.get_unverified_header(minted.token)
    assert header["alg"] == "RS256" and header["typ"] == "JWT"
    assert header["kid"] == oidc_issuer.signing_keys()[0].kid


def test_every_token_has_a_unique_jti(issuer):
    jtis = {jwt.decode(oidc_issuer.mint(SUBJECT, AUDIENCE).token, options={"verify_signature": False})["jti"]
            for _ in range(20)}
    assert len(jtis) == 20


def test_token_for_one_audience_is_refused_for_another(issuer):
    minted = oidc_issuer.mint(SUBJECT, AUDIENCE)
    with pytest.raises(jwt.InvalidAudienceError):
        _verify(minted.token, _jwks_via_endpoint(), audience="api://AzureADTokenExchange")


def test_expired_token_is_refused(issuer):
    minted = oidc_issuer.mint(SUBJECT, AUDIENCE, now=int(time.time()) - 301)
    with pytest.raises(jwt.ExpiredSignatureError):
        _verify(minted.token, _jwks_via_endpoint())
    fresh = oidc_issuer.mint(SUBJECT, AUDIENCE)
    with pytest.raises(jwt.ExpiredSignatureError):
        _verify(fresh.token, _jwks_via_endpoint(), now=fresh.expires_at)


def test_token_signed_by_a_key_not_in_the_jwks_is_refused(issuer):
    forged_key = serialization.load_pem_private_key(PEM_B.encode(), password=None)
    kid = oidc_issuer.signing_keys()[0].kid
    forged = jwt.encode({"iss": ISSUER, "sub": SUBJECT, "aud": AUDIENCE, "iat": int(time.time()),
                         "exp": int(time.time()) + 300}, forged_key, algorithm="RS256", headers={"kid": kid})
    with pytest.raises(jwt.InvalidSignatureError):
        _verify(forged, _jwks_via_endpoint())


def test_mint_refuses_without_subject_audience_or_issuer(issuer, monkeypatch):
    with pytest.raises(oidc_issuer.OidcIssuerError):
        oidc_issuer.mint("", AUDIENCE)
    with pytest.raises(oidc_issuer.OidcIssuerError):
        oidc_issuer.mint(SUBJECT, "")
    monkeypatch.delenv("LAUNCHPAD_OIDC_SIGNING_KEYS")
    with pytest.raises(oidc_issuer.OidcIssuerError):
        oidc_issuer.mint(SUBJECT, AUDIENCE)


def test_minted_token_is_never_in_its_repr(issuer):
    minted = oidc_issuer.mint(SUBJECT, AUDIENCE)
    assert minted.token not in repr(minted) and minted.token not in str(minted)


# --- rotation --------------------------------------------------------------------------------

def test_rotation_publish_then_promote_then_retire(issuer):
    """Step 1 appends B (published, not signing); step 2 moves B first (signs); a token signed by A
    before the switch still verifies until it expires; step 3 drops A."""
    old_token = oidc_issuer.mint(SUBJECT, AUDIENCE).token
    kid_a = jwt.get_unverified_header(old_token)["kid"]

    issuer(PEM_A, PEM_B)
    published = _jwks_via_endpoint()
    assert published["keys"][0]["kid"] == kid_a
    assert jwt.get_unverified_header(oidc_issuer.mint(SUBJECT, AUDIENCE).token)["kid"] == kid_a

    issuer(PEM_B, PEM_A)
    new_token = oidc_issuer.mint(SUBJECT, AUDIENCE).token
    kid_b = jwt.get_unverified_header(new_token)["kid"]
    assert kid_b != kid_a
    both = _jwks_via_endpoint()
    _verify(old_token, both)
    _verify(new_token, both)
    _verify(new_token, published)  # a relying party still holding the step-1 JWKS already knows B

    issuer(PEM_B)
    retired = _jwks_via_endpoint()
    assert [k["kid"] for k in retired["keys"]] == [kid_b]
    with pytest.raises(jwt.InvalidTokenError):
        _verify(old_token, retired)


def test_kid_is_the_rfc7638_thumbprint_and_stable(issuer):
    key = serialization.load_pem_private_key(PEM_A.encode(), password=None)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    canonical = json.dumps({"e": jwk["e"], "kty": "RSA", "n": jwk["n"]}, separators=(",", ":"), sort_keys=True)
    import hashlib

    expected = base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b"=").decode()
    assert oidc_issuer.signing_keys()[0].kid == expected


# --- key and issuer configuration -----------------------------------------------------------

def test_file_keys_must_be_owner_only(tmp_path, monkeypatch):
    key_file = tmp_path / "oidc.pem"
    key_file.write_text(PEM_A)
    key_file.chmod(0o644)
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", f"file:{key_file}")
    with pytest.raises(oidc_issuer.OidcIssuerError, match="group or others"):
        oidc_issuer.signing_keys()
    key_file.chmod(0o600)
    oidc_issuer._load_keys.cache_clear()
    assert len(oidc_issuer.signing_keys()) == 1


@pytest.mark.parametrize("entry", [PEM_A.replace("\n", "\\n"), "plain-text", "enc:v1:abc:garbage"], ids=["inline-pem", "plain-text", "unsealable"])
def test_inline_or_unsealable_keys_are_refused(monkeypatch, entry):
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", entry)
    with pytest.raises(oidc_issuer.OidcIssuerError) as excinfo:
        oidc_issuer.signing_keys()
    assert "PRIVATE KEY" not in str(excinfo.value)


def test_weak_non_rsa_and_duplicate_keys_are_refused(monkeypatch, issuer):
    ec_pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    weak = rsa.generate_private_key(public_exponent=65537, key_size=1024).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    for bad, message in ((ec_pem, "RSA"), (weak, "2048")):
        issuer(bad)
        with pytest.raises(oidc_issuer.OidcIssuerError, match=message):
            oidc_issuer.signing_keys()
    issuer(PEM_A, PEM_A)
    with pytest.raises(oidc_issuer.OidcIssuerError, match="twice"):
        oidc_issuer.signing_keys()


@pytest.mark.parametrize("value", [
    "http://launchpad1.aklamaash.me", "https://launchpad1.aklamaash.me/", "https://launchpad1.aklamaash.me/x",
    "https://launchpad1.aklamaash.me:8443", "https://launchpad1.aklamaash.me?a=b", "https://Launchpad1.aklamaash.me",
    "https://user@launchpad1.aklamaash.me", "launchpad1.aklamaash.me",
])
def test_issuer_must_be_a_bare_lowercase_https_origin(value):
    with pytest.raises(oidc_issuer.OidcIssuerError):
        oidc_issuer.validate_issuer_url(value)


def test_localhost_issuer_only_when_allowed():
    assert oidc_issuer.validate_issuer_url("http://localhost:18080", allow_localhost=True)
    with pytest.raises(oidc_issuer.OidcIssuerError):
        oidc_issuer.validate_issuer_url("http://localhost:18080")
    assert oidc_issuer.validate_issuer_url(ISSUER) == ISSUER


def test_startup_validation_wants_both_or_neither(monkeypatch):
    oidc_issuer.validate_configuration()
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
    with pytest.raises(oidc_issuer.OidcIssuerError, match="both"):
        oidc_issuer.validate_configuration()
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", _sealed(PEM_A))
    oidc_issuer.validate_configuration()
    assert oidc_issuer.issuer_host() == "launchpad1.aklamaash.me"


# --- sealing tools --------------------------------------------------------------------------

def test_seal_command_generates_a_usable_entry_and_prints_no_pem(monkeypatch, capsys):
    call_command("seal_oidc_signing_key", "--generate")
    out = capsys.readouterr().out.strip()
    assert out.startswith("enc:v1:") and "PRIVATE KEY" not in out
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", out)
    assert oidc_issuer.signing_keys()[0].private_key.key_size == 3072


def test_seal_command_refuses_a_non_key(monkeypatch):
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("not a key"))
    with pytest.raises(CommandError):
        call_command("seal_oidc_signing_key")


def test_gen_env_seals_a_key_the_service_can_open():
    spec = importlib.util.spec_from_file_location("gen_env", REPO / "deploy" / "ec2" / "gen-env.py")
    gen_env = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen_env)
    aes = base64.b64encode(os.urandom(32)).decode()
    entry = gen_env.sealed_oidc_signing_key(aes)
    from shared.crypto.github_token import load_keys

    pem, _ = open_token(entry, load_keys(aes, is_dev=False), aad=oidc_issuer.SIGNING_KEY_AAD)
    assert oidc_issuer.parse_private_key(pem).key_size == 3072
