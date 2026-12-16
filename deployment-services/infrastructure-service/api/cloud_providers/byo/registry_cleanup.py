"""Delete the image tags Launchpad pushed to a bring-your-own cluster's registry.

The registry address comes from the customer, so every request goes through the same SSRF guard as
the API server (shared.k8s.endpoint.pin: https only, public addresses only, the vetted IP dialled
with TLS verified against the hostname), with timeouts and no redirects. A bearer-token realm the
registry names is vetted the same way before Launchpad sends it the registry credentials.

Deletion is the OCI distribution API: resolve the tag to its manifest digest, then DELETE the
manifest. Registries that do not allow deletes over the API (405/400 UNSUPPORTED, or 401/403 for
this credential) are reported back with the commands to run instead; nothing is guessed.
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import urllib3
from shared.k8s.endpoint import UnsafeEndpoint, allow_private_endpoints, pin

TIMEOUT = urllib3.Timeout(connect=5, read=30)
MANIFEST_TYPES = (
    "application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json"
)
_CHALLENGE = re.compile(r'(\w+)="([^"]*)"')


@dataclass(frozen=True)
class TagResult:
    repository: str
    tag: str
    outcome: str  # deleted | absent | manual
    reason: str = ""


class RegistryClient:
    """One registry host, pinned. `http=True` only for a test registry with private endpoints allowed."""

    def __init__(self, host: str, username: str, password: str, *, http: bool = False):
        self.host = host
        self.basic = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
        self.bearer: dict[str, str] = {}
        self.http = http
        self.pool = self._pool(host)

    def _pool(self, host_port: str):
        if self.http:
            if not allow_private_endpoints():
                raise UnsafeEndpoint("plain-http registries are allowed only in tests")
            name, _, port = host_port.partition(":")
            return urllib3.HTTPConnectionPool(name, int(port or 80), timeout=TIMEOUT, retries=False)
        pinned = pin(f"https://{host_port}")
        address = urlsplit(pinned.url).hostname
        return urllib3.HTTPSConnectionPool(
            address, pinned.port, timeout=TIMEOUT, retries=False, cert_reqs="CERT_REQUIRED",
            server_hostname=pinned.tls_server_name, assert_hostname=pinned.tls_server_name or address,
        )

    def _send(self, method, path, repository, headers=None):
        headers = {"Host": self.host, **(headers or {})}
        headers["Authorization"] = self.bearer.get(repository, self.basic)
        response = self.pool.request(method, path, headers=headers, redirect=False, preload_content=True)
        if response.status == 401 and repository not in self.bearer:
            challenge = response.headers.get("WWW-Authenticate", "")
            if challenge.lower().startswith("bearer ") and self._token(challenge, repository):
                return self._send(method, path, repository, headers)
        return response

    def _token(self, challenge: str, repository: str) -> bool:
        params = dict(_CHALLENGE.findall(challenge))
        realm = urlsplit(params.get("realm", ""))
        if realm.scheme != ("http" if self.http else "https") or not realm.netloc:
            return False
        pool = self.pool if realm.netloc == self.host else self._pool(realm.netloc)
        query = {"service": params.get("service", ""), "scope": f"repository:{repository}:pull,push,delete"}
        response = pool.request("GET", f"{realm.path or '/'}?{urlencode(query)}",
                                headers={"Host": realm.netloc, "Authorization": self.basic},
                                redirect=False, preload_content=True)
        if response.status != 200:
            return False
        try:
            body = json.loads(response.data or b"{}")
        except ValueError:
            return False
        token = body.get("token") or body.get("access_token")
        if not token:
            return False
        self.bearer[repository] = f"Bearer {token}"
        return True

    def tags(self, repository: str) -> list[str]:
        response = self._send("GET", f"/v2/{repository}/tags/list", repository)
        if response.status != 200:
            return []
        try:
            return list(json.loads(response.data or b"{}").get("tags") or [])
        except ValueError:
            return []

    def delete_tag(self, repository: str, tag: str) -> TagResult:
        head = self._send("HEAD", f"/v2/{repository}/manifests/{tag}", repository, {"Accept": MANIFEST_TYPES})
        if head.status == 404:
            return TagResult(repository, tag, "absent")
        digest = head.headers.get("Docker-Content-Digest", "")
        if head.status != 200 or not digest.startswith("sha256:"):
            return TagResult(repository, tag, "manual", f"the registry answered HTTP {head.status} to a manifest lookup")
        deleted = self._send("DELETE", f"/v2/{repository}/manifests/{digest}", repository)
        if deleted.status in (200, 202):
            return TagResult(repository, tag, "deleted")
        if deleted.status == 404:
            return TagResult(repository, tag, "absent")
        return TagResult(repository, tag, "manual",
                         f"the registry refused the delete (HTTP {deleted.status}); it may not allow deletes over its API")


def split_repository(image_repository: str) -> tuple[str, str]:
    host, _, path = image_repository.partition("/")
    if not host or not path:
        raise ValueError(f"not a repository: {image_repository!r}")
    return host, path


def manual_commands(image_repository: str, tag: str) -> tuple[str, ...]:
    return (f"crane delete {image_repository}:{tag}",
            f"# or delete tag {tag} of {image_repository} in your registry's web console")
