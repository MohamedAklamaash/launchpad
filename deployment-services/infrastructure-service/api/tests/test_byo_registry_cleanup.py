"""Registry tag deletion for bring-your-own teardown (byo/registry_cleanup.py): the OCI delete flow,
the SSRF pin on the registry and on any token realm it names, and the sweep's manual fallbacks."""
import json
import types

import pytest
from api.tests.test_byo_kubernetes import _env, _onboarded, _resolver  # noqa: F401
from shared.k8s.endpoint import UnsafeEndpoint

pytestmark = pytest.mark.django_db
DIGEST = "sha256:" + "a" * 64


def _response(status, headers=None, data=b""):
    return types.SimpleNamespace(status=status, headers=headers or {}, data=data)


class _Pool:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def request(self, method, path, headers=None, redirect=True, preload_content=True):
        assert redirect is False, "registry calls must never follow redirects"
        self.calls.append((method, path, dict(headers or {})))
        for (m, prefix), answer in self.routes.items():
            if m == method and path.startswith(prefix):
                return answer(headers) if callable(answer) else answer
        return _response(404)


def _client(monkeypatch, pools):
    from api.cloud_providers.byo.registry_cleanup import RegistryClient

    monkeypatch.setattr(RegistryClient, "_pool", lambda self, host: pools[host])
    return RegistryClient("ghcr.io", "acme-bot", "pw")


def test_delete_resolves_the_digest_then_deletes_the_manifest(monkeypatch):
    pool = _Pool({
        ("HEAD", "/v2/acme/launchpad/manifests/web-abc"): _response(200, {"Docker-Content-Digest": DIGEST}),
        ("DELETE", f"/v2/acme/launchpad/manifests/{DIGEST}"): _response(202),
    })
    result = _client(monkeypatch, {"ghcr.io": pool}).delete_tag("acme/launchpad", "web-abc")
    assert result.outcome == "deleted"
    assert "application/vnd.oci.image.index.v1+json" in pool.calls[0][2]["Accept"]
    assert all(call[2]["Host"] == "ghcr.io" and call[2]["Authorization"].startswith("Basic ") for call in pool.calls)


@pytest.mark.parametrize(("head", "delete", "outcome"), [
    (_response(404), None, "absent"),
    (_response(200, {"Docker-Content-Digest": DIGEST}), _response(404), "absent"),
    (_response(200, {"Docker-Content-Digest": DIGEST}), _response(405), "manual"),
    (_response(200, {}), None, "manual"),
    (_response(500), None, "manual"),
])
def test_delete_outcomes(monkeypatch, head, delete, outcome):
    routes = {("HEAD", "/v2/"): head}
    if delete is not None:
        routes[("DELETE", "/v2/")] = delete
    assert _client(monkeypatch, {"ghcr.io": _Pool(routes)}).delete_tag("acme/launchpad", "web-abc").outcome == outcome


def test_bearer_challenge_fetches_a_scoped_token_from_the_vetted_realm(monkeypatch):
    challenge = 'Bearer realm="https://auth.example.com/token",service="registry",scope="repository:acme/launchpad:pull"'
    registry = _Pool({
        ("HEAD", "/v2/"): lambda h: (_response(200, {"Docker-Content-Digest": DIGEST}) if h["Authorization"] == "Bearer t0k"
                                     else _response(401, {"WWW-Authenticate": challenge})),
        ("DELETE", "/v2/"): lambda h: _response(202) if h["Authorization"] == "Bearer t0k" else _response(401),
    })
    auth = _Pool({("GET", "/token"): _response(200, data=json.dumps({"token": "t0k"}).encode())})
    assert _client(monkeypatch, {"ghcr.io": registry, "auth.example.com": auth}).delete_tag(
        "acme/launchpad", "web-abc").outcome == "deleted"
    _, path, headers = auth.calls[0]
    assert "scope=repository%3Aacme%2Flaunchpad%3Apull%2Cpush%2Cdelete" in path
    assert headers["Host"] == "auth.example.com" and headers["Authorization"].startswith("Basic ")


def test_a_plain_http_realm_never_gets_the_credentials(monkeypatch):
    challenge = 'Bearer realm="http://auth.example.com/token",service="registry"'
    auth = _Pool({})
    result = _client(monkeypatch, {"ghcr.io": _Pool({("HEAD", "/v2/"): _response(401, {"WWW-Authenticate": challenge})}),
                                   "auth.example.com": auth}).delete_tag("acme/launchpad", "web-abc")
    assert result.outcome == "manual" and auth.calls == []


@pytest.mark.parametrize("address", ["169.254.169.254", "10.1.2.3", "127.0.0.1"])
def test_registry_and_realm_hosts_are_pinned_to_public_addresses(monkeypatch, address):
    from api.cloud_providers.byo.registry_cleanup import RegistryClient

    monkeypatch.setattr("socket.getaddrinfo", _resolver(address))
    with pytest.raises(UnsafeEndpoint):
        RegistryClient("registry.acme.example", "u", "p")


def test_plain_http_is_a_test_only_switch(monkeypatch):
    from api.cloud_providers.byo.registry_cleanup import RegistryClient

    with pytest.raises(UnsafeEndpoint):
        RegistryClient("registry:5000", "u", "p", http=True)


def test_public_registry_is_dialled_at_the_vetted_address_with_sni():
    from api.cloud_providers.byo.registry_cleanup import RegistryClient

    pool = RegistryClient("ghcr.io", "u", "p").pool
    assert pool.host == "203.0.113.10" and pool.port == 443
    assert pool.conn_kw["server_hostname"] == "ghcr.io" and pool.assert_hostname == "ghcr.io"


# ── the teardown sweep ───────────────────────────────────────────────────────────

def _ctx(infra, artifacts):
    from api.cloud_providers.teardown import TeardownContext

    emitted = []
    return TeardownContext(infra=infra, emit=emitted.append, app_artifacts=artifacts), emitted


def test_sweep_deletes_the_pushed_tags_in_the_customer_registry_only(monkeypatch):
    from api.cloud_providers.byo.registry_cleanup import RegistryClient, TagResult
    from api.cloud_providers.registry import adapter_for

    infra = _onboarded()
    seen = []

    def delete_tag(self, repository, tag):
        seen.append((self.host, repository, tag))
        return TagResult(repository, tag, "deleted" if tag != "web-old" else "manual", "HTTP 405")

    monkeypatch.setattr(RegistryClient, "__init__", lambda self, host, *a, **k: setattr(self, "host", host))
    monkeypatch.setattr(RegistryClient, "delete_tag", delete_tag)
    ctx, emitted = _ctx(infra, [
        {"app_id": "1", "name": "web", "image_repository": "", "tags": ["web-0123456789ab", "web-old"]},
        {"app_id": "2", "name": "evil", "image_repository": "attacker.example/x", "tags": ["t"]},
    ])
    results = adapter_for("byo").teardown(infra).sweep(ctx)
    assert seen == [("ghcr.io", "acme/launchpad", "web-0123456789ab"), ("ghcr.io", "acme/launchpad", "web-old")]
    assert [(r.id, r.status) for r in results] == [
        ("ghcr.io/acme/launchpad:web-0123456789ab", "deleted"), ("ghcr.io/acme/launchpad:web-old", "manual")]
    assert results[1].manual_commands[0] == "crane delete ghcr.io/acme/launchpad:web-old"
    assert emitted == results


def test_sweep_without_a_registry_credential_lists_manual_steps(monkeypatch):
    from api.cloud_providers.registry import adapter_for
    from api.models.infrastructure import Infrastructure
    from api.services.provider_onboarding import seal_provider_credential

    infra = _onboarded()
    from api.tests.test_byo_kubernetes import TOKEN

    Infrastructure.objects.filter(id=infra.id).update(provider_credential=seal_provider_credential(
        json.dumps({"token": TOKEN})))
    infra.refresh_from_db()
    ctx, _ = _ctx(infra, [{"app_id": "1", "name": "web", "image_repository": "", "tags": ["web-1"]}])
    [result] = adapter_for("byo").teardown(infra).sweep(ctx)
    assert result.status == "manual" and "no push credential" in result.reason
