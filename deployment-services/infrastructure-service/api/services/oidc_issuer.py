"""Launchpad as an OpenID Connect issuer: the keyless trust customers' clouds federate with.

A customer's cloud (AWS today: an IAM OIDC identity provider plus a role trust policy) trusts
tokens this module signs. Launchpad then exchanges a short-lived token for that customer's
temporary credentials (AWS: sts:AssumeRoleWithWebIdentity), so it needs no cloud account or
key of its own. Provider-neutral: the adapter picks the audience and the subject.

LAUNCHPAD_OIDC_ISSUER        https://<dashboard origin>, no path, query, port or trailing slash.
                             The discovery document and every token's `iss` are this exact string.
LAUNCHPAD_OIDC_SIGNING_KEYS  comma-separated RSA private keys (PEM, at least 2048 bits), each one of:
    enc:v1:...               sealed under PROVIDER_CREDENTIAL_ENCRYPTION_KEYS
                             (`manage.py seal_oidc_signing_key --generate`)
    file:/path               a 0600 file on the host
                             The FIRST key signs; every key is published in the JWKS. Rotation:
                             append the new key, wait out the JWKS cache, move it to the front,
                             then drop the old one after one more cache period (RUNBOOK §4f).

Both unset: the issuer is off, the endpoints answer 404 and nothing is minted. Private keys are
only ever held in memory; neither they nor minted tokens are logged or returned by a public route.
"""
import base64
import hashlib
import json
import os
import secrets
import stat
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

SIGNING_KEY_AAD = b"launchpad:oidc-signing-key:v1"
ALGORITHM = "RS256"
TOKEN_TTL_SECONDS = 300
MIN_RSA_BITS = 2048
JWKS_PATH = "/.well-known/jwks.json"
DISCOVERY_PATH = "/.well-known/openid-configuration"
CACHE_MAX_AGE_SECONDS = 300
_SEALED = "enc:"
_FILE = "file:"


class OidcIssuerError(Exception):
    pass


@dataclass(frozen=True)
class SigningKey:
    kid: str
    private_key: rsa.RSAPrivateKey

    def public_jwk(self) -> dict:
        numbers = self.private_key.public_key().public_numbers()
        return {"kty": "RSA", "use": "sig", "alg": ALGORITHM, "kid": self.kid,
                "n": _b64_uint(numbers.n), "e": _b64_uint(numbers.e)}


@dataclass(frozen=True)
class MintedToken:
    token: str
    expires_at: int

    def __repr__(self) -> str:
        return f"MintedToken(expires_at={self.expires_at})"


def _b64_uint(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def jwk_thumbprint(public_key: rsa.RSAPublicKey) -> str:
    """RFC 7638 thumbprint: a kid that is stable for the key and needs no bookkeeping."""
    numbers = public_key.public_numbers()
    canonical = json.dumps({"e": _b64_uint(numbers.e), "kty": "RSA", "n": _b64_uint(numbers.n)},
                           separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b"=").decode("ascii")


def _raw_issuer() -> str:
    return os.environ.get("LAUNCHPAD_OIDC_ISSUER", "").strip()


def _raw_keys() -> str:
    return os.environ.get("LAUNCHPAD_OIDC_SIGNING_KEYS", "").strip()


def configured() -> bool:
    return bool(_raw_issuer()) and bool(_raw_keys())


def validate_issuer_url(value: str, *, allow_localhost: bool = False) -> str:
    parts = urlsplit(value)
    local = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")
    if parts.scheme != "https" and not (allow_localhost and local):
        raise OidcIssuerError("LAUNCHPAD_OIDC_ISSUER must be an https:// URL")
    if not parts.hostname or parts.path or parts.query or parts.fragment or "#" in value or "?" in value \
            or parts.username or parts.password:
        raise OidcIssuerError("LAUNCHPAD_OIDC_ISSUER must be a bare origin: no path, query or trailing slash")
    if parts.port is not None and not local:
        raise OidcIssuerError("LAUNCHPAD_OIDC_ISSUER must not carry a port (AWS rejects one)")
    if parts.netloc != parts.netloc.lower():
        raise OidcIssuerError("LAUNCHPAD_OIDC_ISSUER host must be lowercase")
    return value


def issuer() -> str:
    from api.common.envs.application import app_config
    from shared.mode import is_dev_mode

    raw = _raw_issuer()
    if not raw:
        raise OidcIssuerError("LAUNCHPAD_OIDC_ISSUER is not set")
    return validate_issuer_url(raw, allow_localhost=is_dev_mode(app_config.mode))


def issuer_host() -> str:
    """The issuer without its scheme: AWS's OIDC provider name and condition-key prefix."""
    return urlsplit(issuer()).netloc


def _open_sealed(value: str) -> str:
    from api.services.provider_onboarding import _credential_keys
    from shared.crypto.github_token import GithubTokenCryptoError, open_token

    try:
        pem, _ = open_token(value, _credential_keys(), aad=SIGNING_KEY_AAD)
    except GithubTokenCryptoError:
        raise OidcIssuerError("a LAUNCHPAD_OIDC_SIGNING_KEYS entry could not be unsealed") from None
    return pem


def _read_file(path: str) -> str:
    target = Path(path)
    try:
        if target.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise OidcIssuerError("a LAUNCHPAD_OIDC_SIGNING_KEYS file must not be readable by group or others")
        return target.read_text()
    except OSError:
        raise OidcIssuerError("a LAUNCHPAD_OIDC_SIGNING_KEYS file is not readable") from None


def parse_private_key(pem: str) -> rsa.RSAPrivateKey:
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError):
        raise OidcIssuerError("a LAUNCHPAD_OIDC_SIGNING_KEYS entry is not an unencrypted PEM private key") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise OidcIssuerError("LAUNCHPAD_OIDC_SIGNING_KEYS entries must be RSA keys")
    if key.key_size < MIN_RSA_BITS:
        raise OidcIssuerError(f"LAUNCHPAD_OIDC_SIGNING_KEYS entries must be at least {MIN_RSA_BITS} bits")
    return key


def _entry_pem(entry: str) -> str:
    if entry.startswith(_SEALED):
        return _open_sealed(entry)
    if entry.startswith(_FILE):
        return _read_file(entry[len(_FILE):])
    raise OidcIssuerError("LAUNCHPAD_OIDC_SIGNING_KEYS entries must be sealed (enc:...) or file:/path")


@lru_cache(maxsize=4)
def _load_keys(raw: str) -> tuple[SigningKey, ...]:
    entries = [e.strip() for e in raw.split(",") if e.strip()]
    if not entries:
        raise OidcIssuerError("LAUNCHPAD_OIDC_SIGNING_KEYS is not set")
    keys, seen = [], set()
    for entry in entries:
        private_key = parse_private_key(_entry_pem(entry))
        kid = jwk_thumbprint(private_key.public_key())
        if kid in seen:
            raise OidcIssuerError("LAUNCHPAD_OIDC_SIGNING_KEYS lists the same key twice")
        seen.add(kid)
        keys.append(SigningKey(kid=kid, private_key=private_key))
    return tuple(keys)


def signing_keys() -> tuple[SigningKey, ...]:
    return _load_keys(_raw_keys())


def jwks() -> dict:
    return {"keys": [key.public_jwk() for key in signing_keys()]}


def discovery_document() -> dict:
    origin = issuer()
    return {
        "issuer": origin,
        "jwks_uri": origin + JWKS_PATH,
        "response_types_supported": ["id_token"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": [ALGORITHM],
        "claims_supported": ["iss", "sub", "aud", "iat", "nbf", "exp", "jti"],
        "scopes_supported": ["openid"],
    }


def validate_configuration() -> None:
    """Startup check: a configured issuer with a bad URL or unreadable key fails the boot, not an onboarding."""
    if not (_raw_issuer() or _raw_keys()):
        return
    if not configured():
        raise OidcIssuerError("set both LAUNCHPAD_OIDC_ISSUER and LAUNCHPAD_OIDC_SIGNING_KEYS, or neither")
    issuer()
    signing_keys()


def mint(subject: str, audience: str, *, now: int | None = None) -> MintedToken:
    """A token for one subject and one audience, valid TOKEN_TTL_SECONDS. Internal use only."""
    if not subject or not audience:
        raise OidcIssuerError("a token needs a subject and an audience")
    if not configured():
        raise OidcIssuerError("Launchpad's OIDC issuer is not configured on this deployment")
    key = signing_keys()[0]
    issued = int(time.time()) if now is None else int(now)
    expires = issued + TOKEN_TTL_SECONDS
    claims = {"iss": issuer(), "sub": subject, "aud": audience, "iat": issued, "nbf": issued,
              "exp": expires, "jti": secrets.token_urlsafe(16)}
    token = jwt.encode(claims, key.private_key, algorithm=ALGORITHM, headers={"kid": key.kid, "typ": "JWT"})
    return MintedToken(token=token, expires_at=expires)


def generate_private_key_pem(bits: int = 3072) -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()
