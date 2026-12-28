"""Reaching a customer-run Kubernetes API server with the ServiceAccount token sealed at onboarding.

Only this service opens the sealed credential. Every dial is pinned to an address that passed
shared.k8s.endpoint (no private, loopback, link-local or metadata targets), TLS is verified
against the CA the onboarding script reported, and every call has connect/read timeouts
(shared.k8s.client). Errors are mapped to the fixed messages in provisioning_messages, so no
token, CA or upstream body reaches a log line or an API response.
"""
import base64
import binascii
import json
import re
import ssl
import time

from api.cloud_providers.adapters.base import IdentityError, ProvisioningUnavailable
from api.services import provisioning_messages as msg
from shared.k8s.endpoint import UnsafeEndpoint, pin

ACCESS_TTL_SECONDS = 3600
MAX_CA_BYTES = 64 * 1024
MAX_TOKEN_CHARS = 8192
# Amazon ECR authorization tokens are about 4.3 KB; GitHub, GitLab and Docker Hub tokens are far shorter.
MAX_REGISTRY_SECRET_CHARS = 8192
_TOKEN = re.compile(rf"[A-Za-z0-9._-]{{20,{MAX_TOKEN_CHARS}}}")
_PEM_CERT = re.compile(rb"-----BEGIN CERTIFICATE-----")


def normalize_ca(ca_data) -> str:
    if not isinstance(ca_data, str) or not ca_data.strip() or len(ca_data) > MAX_CA_BYTES * 2:
        raise IdentityError("identity.ca_data must be the base64 PEM CA bundle of the API server")
    try:
        pem = base64.b64decode(ca_data.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise IdentityError("identity.ca_data must be base64") from None
    if len(pem) > MAX_CA_BYTES or not _PEM_CERT.search(pem):
        raise IdentityError("identity.ca_data must hold at least one PEM certificate")
    from cryptography import x509

    try:
        certs = x509.load_pem_x509_certificates(pem)
    except ValueError:
        raise IdentityError("identity.ca_data holds a certificate that does not parse") from None
    if not certs:
        raise IdentityError("identity.ca_data must hold at least one PEM certificate")
    return base64.b64encode(pem).decode("ascii")


def validate_token(token) -> str:
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise IdentityError("credentials.token must be the ServiceAccount token")
    return token


def validate_registry_secret(value, field) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_REGISTRY_SECRET_CHARS or "\n" in value:
        raise IdentityError(f"credentials.{field} is invalid")
    return value


def seal(credential: dict) -> str:
    from api.services.provider_onboarding import seal_provider_credential

    return seal_provider_credential(json.dumps(credential, sort_keys=True))


def open_credential(infra, *, require_token: bool = True) -> dict:
    from api.services.provider_onboarding import open_provider_credential

    if not infra.provider_credential:
        raise ProvisioningUnavailable(msg.BYO_NO_TOKEN)
    try:
        credential = json.loads(open_provider_credential(infra.provider_credential))
    except Exception:
        raise ProvisioningUnavailable(msg.BYO_CREDENTIAL_UNREADABLE) from None
    if not isinstance(credential, dict) or (require_token and not credential.get("token")):
        raise ProvisioningUnavailable(msg.BYO_NO_TOKEN)
    return credential


def _identity(infra, *, require_ca: bool = True) -> dict:
    identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
    if not identity.get("server") or not identity.get("namespace") or (require_ca and not identity.get("ca_data")):
        raise ProvisioningUnavailable(msg.BYO_NO_IDENTITY)
    return identity


def _pinned(identity):
    try:
        return pin(identity["server"])
    except UnsafeEndpoint as e:
        raise ProvisioningUnavailable(msg.byo_unsafe_server(str(e))) from None


def access(infra, *, clock=time.time) -> dict:
    identity = _identity(infra)
    credential = open_credential(infra)
    pinned = _pinned(identity)
    return {
        "endpoint": pinned.url,
        "tls_server_name": pinned.tls_server_name,
        "ca_data": identity["ca_data"],
        "token": credential["token"],
        "expires_at": int(clock()) + ACCESS_TTL_SECONDS,
    }


def registry_login(infra) -> dict:
    """The sealed registry push credential (teardown deletes pushed tags with it). Agent-mode
    infrastructures hold no ServiceAccount token or CA, only the registry credential."""
    identity = _identity(infra, require_ca=identity_requires_ca(infra))
    registry = str(identity.get("registry") or "")
    credential = open_credential(infra, require_token=identity_requires_ca(infra))
    if not registry or not credential.get("registry_username") or not credential.get("registry_password"):
        raise ProvisioningUnavailable(msg.BYO_NO_REGISTRY)
    return {
        "registry": registry.split("/", 1)[0],
        "username": credential["registry_username"],
        "password": credential["registry_password"],
        "expires_in": ACCESS_TTL_SECONDS,
    }


def required_checks(policy_data) -> list[tuple[str, str, str, str | None, str | None]]:
    checks = []
    for rule in policy_data.rules():
        for resource in rule["resources"]:
            kind, _, sub = resource.partition("/")
            for verb in rule["verbs"]:
                for object_name in rule.get("resourceNames") or [None]:
                    checks.append((rule["apiGroups"][0], kind, verb, sub or None, object_name))
    return checks


def translate_error(error) -> ProvisioningUnavailable:
    """One fixed message per failure class, so a customer can tell DNS, TLS, firewall, auth and RBAC
    apart from the dashboard. Never carries the upstream text, which could hold the token."""
    from kubernetes.client.rest import ApiException
    from urllib3.exceptions import (
        MaxRetryError,
        NewConnectionError,
        ProtocolError,
        SSLError,
    )

    if isinstance(error, ApiException):
        if error.status == 401:
            return ProvisioningUnavailable(msg.BYO_TOKEN_REJECTED)
        if error.status == 403:
            return ProvisioningUnavailable(msg.BYO_FORBIDDEN)
        return ProvisioningUnavailable(msg.byo_api_error(error.status or 0))
    cause = error.reason if isinstance(error, MaxRetryError) else error
    if isinstance(cause, SSLError | ssl.SSLError):
        text = str(cause).lower()
        if "hostname mismatch" in text or "doesn't match" in text or "certificateerror" in text or "ip address mismatch" in text:
            return ProvisioningUnavailable(msg.BYO_TLS_NAME_MISMATCH)
        return ProvisioningUnavailable(msg.BYO_TLS_FAILED)
    text = str(cause).lower()
    if isinstance(cause, NewConnectionError | ConnectionRefusedError) or "connection refused" in text:
        return ProvisioningUnavailable(msg.BYO_CONNECTION_REFUSED)
    if isinstance(cause, ProtocolError | ConnectionResetError) or "connection reset" in text or "remote end closed" in text:
        return ProvisioningUnavailable(msg.BYO_CONNECTION_RESET)
    return ProvisioningUnavailable(msg.BYO_UNREACHABLE)


def probe(infra, policy_data) -> tuple[str, list[str]]:
    """Connects with the sealed token and asks the API server what it may do in the namespace.

    Returns the server's version and every (verb resource) the Role is missing.
    """
    from api.cloud_providers.byo.transport import transport_for

    # Agent mode never dials the API server, so it needs no CA here; the agent trusts the in-cluster one.
    identity = _identity(infra, require_ca=identity_requires_ca(infra))
    namespace = identity["namespace"]
    with transport_for(infra) as transport:
        status, version_body = transport.request("GET", "/version")
        if status != 200:
            raise translate_error(_api_exception(status))
        missing = []
        for group, resource, verb, sub, object_name in required_checks(policy_data):
            attributes = {"namespace": namespace, "group": group, "resource": resource, "verb": verb}
            if sub:
                attributes["subresource"] = sub
            if object_name:
                attributes["name"] = object_name
            status, review = transport.request(
                "POST", "/apis/authorization.k8s.io/v1/selfsubjectaccessreviews",
                body={"apiVersion": "authorization.k8s.io/v1", "kind": "SelfSubjectAccessReview",
                      "spec": {"resourceAttributes": attributes}},
            )
            if status not in (200, 201):
                raise translate_error(_api_exception(status))
            if not (review.get("status") or {}).get("allowed"):
                missing.append(f"{verb} {resource}/{sub}" if sub else f"{verb} {resource}")
    return str(version_body.get("gitVersion") or "unknown"), missing


def identity_requires_ca(infra) -> bool:
    identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
    return identity.get("connect_mode") != "agent"


def _api_exception(status):
    from kubernetes.client.rest import ApiException

    return ApiException(status=status, reason="")
