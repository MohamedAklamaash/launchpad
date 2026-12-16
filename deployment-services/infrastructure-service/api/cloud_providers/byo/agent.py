"""Agent mode for a bring-your-own Kubernetes cluster Launchpad cannot dial (the on-prem case).

Nothing dials in. A small Deployment in the customer's Launchpad namespace (k8s-agent/agent.py,
running as the same launchpad-deployer ServiceAccount) long-polls this service over outbound
HTTPS, authenticated by a per-cluster *agent token*; each command it receives is a Kubernetes
REST call signed here with the cluster's Ed25519 *signing key*; the agent verifies the signature
and its own allowlist, runs the call with its projected ServiceAccount token, and posts the result.

What Launchpad holds: the SHA-256 of the agent token and the public key in
Infrastructure.provider_identity, the signing key sealed in provider_credential (so the usual
credential wipe forgets the agent). No kubeconfig, no ServiceAccount token.

AgentTransport is the ClusterTransport (byo/transport.py) over this channel: the probe, discovery,
teardown and application-service's relay all use it unchanged.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import timedelta

from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.cloud_providers.byo.transport import ClusterTransport
from api.services import provisioning_messages as msg
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

TOKEN_PREFIX = "lpa_"
COMMAND_TTL_SECONDS = 120
MAX_RESULT_BYTES = 8 * 1024 * 1024
DEFAULTS = {
    "BYO_AGENT_POLL_WAIT_SECONDS": 8,          # under the gateway's 10 s proxy timeout
    "BYO_AGENT_COMMAND_TIMEOUT_SECONDS": 60,
    "BYO_AGENT_OFFLINE_AFTER_SECONDS": 90,
    "BYO_AGENT_CONNECT_WAIT_SECONDS": 300,
    "BYO_AGENT_IMAGE": "mohamedaklamaash/launchpad-k8s-agent:latest",
}


def setting(name):
    return getattr(settings, name, DEFAULTS[name])


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_material() -> dict:
    """A fresh agent token and Ed25519 key pair. The token and the private key are returned once,
    for the onboarding response and the sealed credential; only hashes/public parts persist in clear."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return {
        "token": token,
        "token_hash": hash_token(token),
        "public_key": base64.b64encode(public).decode(),
        "signing_key": base64.b64encode(raw).decode(),
    }


def rotate(infra, *, image: str, rules: dict) -> dict:
    """Mints the agent's token and signing key (first install or rotation), persists only the hash,
    the public key and the sealed signing key, and returns what the script installs, once. Any
    previous token stops authenticating immediately."""
    from api.models.infrastructure import Infrastructure
    from api.services.provider_onboarding import (
        open_provider_credential,
        seal_provider_credential,
    )

    material = issue_material()
    secret = json.loads(open_provider_credential(infra.provider_credential)) if infra.provider_credential else {}
    secret["agent_signing_key"] = material["signing_key"]
    identity = {**(infra.provider_identity or {}), "agent_token_hash": material["token_hash"],
                "agent_public_key": material["public_key"]}
    sealed = seal_provider_credential(json.dumps(secret, sort_keys=True))
    Infrastructure.objects.filter(id=infra.id).update(provider_identity=identity, provider_credential=sealed)
    infra.provider_identity, infra.provider_credential = identity, sealed
    return {"token": material["token"], "public_key": material["public_key"], "image": image, "rules": rules}


def is_agent_mode(infra) -> bool:
    identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
    return identity.get("connect_mode") == "agent"


def authenticate(infra_id, bearer) -> object | None:
    """The infrastructure whose live agent token matches, or None. Constant-time on the hash."""
    from api.models.infrastructure import Infrastructure

    if not bearer or not str(bearer).startswith(TOKEN_PREFIX):
        return None
    try:
        infra = Infrastructure.objects.filter(id=uuid.UUID(str(infra_id))).first()
    except (ValueError, TypeError):
        return None
    if infra is None or infra.exited_at is not None or not is_agent_mode(infra):
        return None
    expected = str((infra.provider_identity or {}).get("agent_token_hash") or "")
    if not expected or not hmac.compare_digest(hash_token(str(bearer)).encode(), expected.encode()):
        return None
    return infra


def forget(infra) -> None:
    """Revoke: the agent's next poll is a 401 and it exits. Clears the hash and public key from the
    identity; the signing key goes with provider_credential, which the caller wipes."""
    from api.models.cluster_agent import ClusterAgent, ClusterAgentCommand
    from api.models.infrastructure import Infrastructure

    identity = dict(infra.provider_identity or {})
    identity.pop("agent_token_hash", None)
    identity.pop("agent_public_key", None)
    with transaction.atomic():
        Infrastructure.objects.filter(id=infra.id).update(provider_identity=identity)
        ClusterAgentCommand.objects.filter(infrastructure_id=infra.id).delete()
        ClusterAgent.objects.filter(infrastructure_id=infra.id).delete()
    infra.provider_identity = identity


def _signing_key(infra):
    from api.cloud_providers.byo.cluster import open_credential
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    credential = open_credential(infra, require_token=False)
    raw = credential.get("agent_signing_key")
    if not raw:
        raise ProvisioningUnavailable(msg.BYO_AGENT_NOT_INSTALLED)
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw))


def canonical(command: dict) -> bytes:
    fields = {k: command[k] for k in ("id", "infra_id", "method", "path", "query", "body_sha256", "iat", "exp")}
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()


def body_digest(body) -> str:
    if body is None:
        return ""
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def sign_command(infra, method: str, path: str, params=None, body=None, *, ttl=COMMAND_TTL_SECONDS, clock=time.time) -> dict:
    now = int(clock())
    command = {
        "id": uuid.uuid4().hex, "infra_id": str(infra.id), "method": method.upper(), "path": path,
        "query": sorted([str(k), str(v)] for k, v in (params or {}).items()),
        "body_sha256": body_digest(body), "iat": now, "exp": now + ttl, "body": body,
    }
    command["signature"] = base64.b64encode(_signing_key(infra).sign(canonical(command))).decode()
    return command


def record_seen(infra, *, agent_version: str = "", namespace: str = "") -> None:
    from api.models.cluster_agent import ClusterAgent

    ClusterAgent.objects.update_or_create(
        infrastructure_id=infra.id,
        defaults={"last_seen_at": timezone.now(), "agent_version": agent_version[:32], "namespace": namespace[:63]},
    )


def last_seen(infra):
    from api.models.cluster_agent import ClusterAgent

    agent = ClusterAgent.objects.filter(infrastructure_id=infra.id).first()
    return agent.last_seen_at if agent else None


def is_online(infra) -> bool:
    seen = last_seen(infra)
    return seen is not None and timezone.now() - seen <= timedelta(seconds=setting("BYO_AGENT_OFFLINE_AFTER_SECONDS"))


def wait_for_agent(infra, *, timeout=None, sleep=time.sleep, clock=time.monotonic) -> bool:
    """True once the agent has polled at least once (first install), False when it did not within
    BYO_AGENT_CONNECT_WAIT_SECONDS."""
    deadline = clock() + (timeout if timeout is not None else setting("BYO_AGENT_CONNECT_WAIT_SECONDS"))
    while True:
        if is_online(infra):
            return True
        if clock() >= deadline:
            return False
        sleep(2)


def next_command(infra, *, wait=None, sleep=time.sleep, clock=time.monotonic):
    """The agent's poll: the oldest pending command, marked RUNNING, or None after `wait` seconds."""
    from api.models.cluster_agent import ClusterAgentCommand

    deadline = clock() + (wait if wait is not None else setting("BYO_AGENT_POLL_WAIT_SECONDS"))
    while True:
        _expire_stale(infra)
        with transaction.atomic():
            pending = ClusterAgentCommand.objects.filter(
                infrastructure_id=infra.id, status=ClusterAgentCommand.PENDING, expires_at__gt=timezone.now(),
            ).order_by("created_at")
            if connection.features.has_select_for_update_skip_locked:
                pending = pending.select_for_update(skip_locked=True)
            command = pending.first()
            if command is not None:
                # One agent per cluster may still run two replicas: only the first claim wins.
                claimed = ClusterAgentCommand.objects.filter(id=command.id, status=ClusterAgentCommand.PENDING).update(
                    status=ClusterAgentCommand.RUNNING, picked_at=timezone.now())
                if claimed:
                    return command.signed
        if clock() >= deadline:
            return None
        sleep(0.5)


def queue_command(infra, signed: dict, *, timeout):
    """Stores a signed command under the id the signature covers, so the agent's result names it."""
    from api.models.cluster_agent import ClusterAgentCommand

    return ClusterAgentCommand.objects.create(
        id=uuid.UUID(signed["id"]), infrastructure_id=infra.id, signed=signed,
        expires_at=timezone.now() + timedelta(seconds=timeout),
    )


def complete_command(infra, command_id, *, status, body, error="") -> bool:
    from api.models.cluster_agent import ClusterAgentCommand

    try:
        key = uuid.UUID(str(command_id))
    except (ValueError, TypeError):
        return False
    if len(json.dumps(body or {})) > MAX_RESULT_BYTES:
        body, error = {}, error or "result too large"
    updated = ClusterAgentCommand.objects.filter(
        id=key, infrastructure_id=infra.id, status__in=(ClusterAgentCommand.PENDING, ClusterAgentCommand.RUNNING),
    ).update(status=ClusterAgentCommand.DONE, result_status=int(status or 0), result_body=body,
             error=str(error or "")[:2000], completed_at=timezone.now())
    return bool(updated)


def _expire_stale(infra) -> None:
    from api.models.cluster_agent import ClusterAgentCommand

    now = timezone.now()
    ClusterAgentCommand.objects.filter(
        infrastructure_id=infra.id, status__in=(ClusterAgentCommand.PENDING, ClusterAgentCommand.RUNNING),
        expires_at__lte=now,
    ).update(status=ClusterAgentCommand.EXPIRED)
    ClusterAgentCommand.objects.filter(infrastructure_id=infra.id, expires_at__lte=now - timedelta(hours=1)).delete()


class AgentTransport(ClusterTransport):
    """Kubernetes REST through the in-cluster agent. (401, {}) when Launchpad has revoked the agent
    or the cluster rejected its ServiceAccount token (the revocation proof teardown looks for);
    ProvisioningUnavailable(BYO_AGENT_OFFLINE) when no agent is polling."""

    def __init__(self, infra, *, timeout=None, sleep=time.sleep, clock=time.monotonic):
        self.infra = infra
        self.timeout = timeout if timeout is not None else setting("BYO_AGENT_COMMAND_TIMEOUT_SECONDS")
        self.sleep = sleep
        self.clock = clock

    def request(self, method, path, params=None, body=None):
        from api.models.cluster_agent import ClusterAgentCommand

        identity = self.infra.provider_identity if isinstance(self.infra.provider_identity, dict) else {}
        if not identity.get("agent_token_hash"):
            return 401, {}
        if not is_online(self.infra):
            raise ProvisioningUnavailable(msg.BYO_AGENT_OFFLINE)
        signed = sign_command(self.infra, method, path, params, body, ttl=max(COMMAND_TTL_SECONDS, int(self.timeout) + 30))
        command = queue_command(self.infra, signed, timeout=self.timeout)
        deadline = self.clock() + self.timeout
        while True:
            command.refresh_from_db(fields=["status", "result_status", "result_body", "error"])
            if command.status == ClusterAgentCommand.DONE:
                return self._outcome(command)
            if command.status == ClusterAgentCommand.EXPIRED or self.clock() >= deadline:
                ClusterAgentCommand.objects.filter(id=command.id).exclude(status=ClusterAgentCommand.DONE).update(
                    status=ClusterAgentCommand.EXPIRED)
                raise ProvisioningUnavailable(msg.BYO_AGENT_TIMEOUT)
            self.sleep(0.25)

    @staticmethod
    def _outcome(command):
        status = int(command.result_status or 0)
        body = command.result_body if isinstance(command.result_body, dict) else {}
        if status == 0:
            # The agent refused or could not run the command; say so without echoing cluster details.
            raise ProvisioningUnavailable(msg.byo_agent_refused(command.error))
        return status, body
