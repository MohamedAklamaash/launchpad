"""Launchpad's own multi-tenant Entra app: its client id and the certificate it signs in with.

Customers grant this one app access (admin consent + a role assignment on one resource group),
so no per-customer secret is stored. The certificate's private key is only ever held in memory.

AZURE_PLATFORM_CLIENT_ID     the app's client id (a GUID)
AZURE_PLATFORM_CERTIFICATE   where the PEM (private key + certificate) comes from, one of:
    enc:v1:...               the PEM sealed under PROVIDER_CREDENTIAL_ENCRYPTION_KEYS
                             (seal it with `manage.py seal_azure_platform_certificate`)
    file:/path               a 0600 file on the host, e.g. a Key Vault certificate downloaded
                             at deploy time (`az keyvault secret download ...`, RUNBOOK §4e)

Both unset: consent onboarding is unavailable and Azure keeps the per-customer client secret.
"""
import os
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

PLATFORM_CERTIFICATE_AAD = b"launchpad:azure-platform-certificate:v1"
_SEALED = "enc:"
_FILE = "file:"


class PlatformIdentityError(Exception):
    pass


@dataclass(frozen=True)
class PlatformCertificate:
    private_key: rsa.RSAPrivateKey
    certificate: x509.Certificate

    @property
    def der(self) -> bytes:
        return self.certificate.public_bytes(serialization.Encoding.DER)


def client_id() -> str | None:
    raw = os.environ.get("AZURE_PLATFORM_CLIENT_ID", "").strip()
    if not raw:
        return None
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        raise PlatformIdentityError("AZURE_PLATFORM_CLIENT_ID must be a GUID") from None


def _certificate_source() -> str:
    return os.environ.get("AZURE_PLATFORM_CERTIFICATE", "").strip()


def configured() -> bool:
    return bool(os.environ.get("AZURE_PLATFORM_CLIENT_ID", "").strip()) and bool(_certificate_source())


def _open_sealed(value: str) -> str:
    from api.services.provider_onboarding import _credential_keys
    from shared.crypto.github_token import GithubTokenCryptoError, open_token

    try:
        pem, _ = open_token(value, _credential_keys(), aad=PLATFORM_CERTIFICATE_AAD)
    except GithubTokenCryptoError:
        raise PlatformIdentityError("AZURE_PLATFORM_CERTIFICATE could not be unsealed") from None
    return pem


def _read_file(path: str) -> str:
    target = Path(path)
    try:
        mode = target.stat().st_mode
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise PlatformIdentityError("AZURE_PLATFORM_CERTIFICATE file must not be readable by group or others")
        return target.read_text()
    except OSError:
        raise PlatformIdentityError("AZURE_PLATFORM_CERTIFICATE file is not readable") from None


def _pem_text() -> str:
    source = _certificate_source()
    if source.startswith(_SEALED):
        return _open_sealed(source)
    if source.startswith(_FILE):
        return _read_file(source[len(_FILE):])
    raise PlatformIdentityError("AZURE_PLATFORM_CERTIFICATE must be a sealed value (enc:...) or file:/path")


def parse_pem(pem: str) -> PlatformCertificate:
    data = pem.encode()
    try:
        key = serialization.load_pem_private_key(data, password=None)
        certificate = x509.load_pem_x509_certificate(data)
    except ValueError:
        raise PlatformIdentityError("AZURE_PLATFORM_CERTIFICATE is not a PEM private key and certificate") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise PlatformIdentityError("AZURE_PLATFORM_CERTIFICATE key must be RSA")
    if certificate.public_key().public_numbers() != key.public_key().public_numbers():
        raise PlatformIdentityError("AZURE_PLATFORM_CERTIFICATE key does not match its certificate")
    return PlatformCertificate(private_key=key, certificate=certificate)


def certificate() -> PlatformCertificate:
    if not configured():
        raise PlatformIdentityError("Launchpad's Azure app is not configured on this deployment")
    return parse_pem(_pem_text())
