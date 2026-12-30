"""GitLab and Bitbucket Cloud as source providers: connecting with a pasted token, browsing repositories,
building from an archive, webhooks and previews, against fake servers speaking the providers' REST
shapes (api/tests/source_fakes.py). Nothing here talks to gitlab.com or bitbucket.org."""
import base64
import hashlib
import hmac
import json
import tarfile
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings as django_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from api.tests.source_fakes import (
    BITBUCKET_TOKEN,
    GITLAB_TOKEN,
    OTHER_SHA,
    SHA,
    FakeBitbucket,
    FakeGitLab,
)

HOSTS_ENV = "CLOUD_API_ENDPOINT_URL_SOURCE_TEST_HOSTS"


@pytest.fixture(autouse=True)
def prod_mode_with_flag(monkeypatch, settings):
    from api.sources import lookup

    settings.SOURCE_PROVIDERS_ENABLED = True
    monkeypatch.setattr(lookup, "app_config", SimpleNamespace(mode="prod"))


@pytest.fixture
def test_hosts(monkeypatch):
    monkeypatch.setenv(HOSTS_ENV, "1")


@pytest.fixture
def gitlab(test_hosts):
    server = FakeGitLab()
    yield server
    server.stop()


@pytest.fixture
def bitbucket(test_hosts, monkeypatch):
    server = FakeBitbucket()
    monkeypatch.setenv("CLOUD_API_ENDPOINT_URL_BITBUCKET_API", server.api_base)
    monkeypatch.setenv("CLOUD_API_ENDPOINT_URL_BITBUCKET_WEB", server.base)
    yield server
    server.stop()


@pytest.fixture
def user(schema_db):
    from api.models.user import User

    return User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")


def call(view, user, method="get", path="/x/", data=None, **kwargs):
    request = getattr(APIRequestFactory(), method)(path, data=data, format="json") if data is not None \
        else getattr(APIRequestFactory(), method)(path)
    force_authenticate(request, user=user)
    return view(request, **kwargs)


def connect(user, provider, token, **body):
    from api.views.source_providers import source_connection

    return call(source_connection, user, "put", data={"token": token, **body}, provider=provider)


def gitlab_connected(user, gitlab):
    response = connect(user, "gitlab", GITLAB_TOKEN, base_url=gitlab.base)
    assert response.status_code == 200, response.data
    return response


def bitbucket_connected(user):
    response = connect(user, "bitbucket", BITBUCKET_TOKEN)
    assert response.status_code == 200, response.data


def make_app(user, provider, url, branch="main", secret="whsec-" + "s" * 20, **extra):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure

    infra = Infrastructure.objects.create(user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="aws", code="123456789012")
    return Application.objects.create(
        name=f"app-{uuid.uuid4().hex[:6]}", user=user, infrastructure=infra, source_provider=provider,
        project_remote_url=url, project_branch=branch, project_commit_hash="c" * 40,
        github_webhook_secret=secret, port=3000, **extra,
    )


# ── connecting, sealing ──────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_connect_validates_live_and_seals_the_token(user, gitlab):
    from api.models.source_credential import SourceCredential

    response = gitlab_connected(user, gitlab)

    assert response.data == {"provider": "gitlab", "base_url": gitlab.base, "account_label": "alice"}
    assert GITLAB_TOKEN not in json.dumps(response.data)
    row = SourceCredential.objects.get(user=user)
    assert row.sealed_token.startswith("enc:v1:") and GITLAB_TOKEN not in row.sealed_token
    assert all(r["headers"].get("authorization") == f"Bearer {GITLAB_TOKEN}" for r in gitlab.requests)
    assert not any(GITLAB_TOKEN in r["raw_path"] or GITLAB_TOKEN in json.dumps(r["query"]) for r in gitlab.requests)


@pytest.mark.django_db
def test_a_sealed_token_opens_only_for_its_own_provider(user, gitlab):
    from shared.crypto.github_token import GithubTokenCryptoError, open_token

    from api.models.source_credential import SourceCredential

    gitlab_connected(user, gitlab)
    sealed = SourceCredential.objects.get(user=user).sealed_token
    keys = django_settings.GITHUB_TOKEN_ENCRYPTION_KEYS
    assert open_token(sealed, keys, aad=b"launchpad:source-token:v1:gitlab")[0] == GITLAB_TOKEN
    for wrong in (b"launchpad:source-token:v1:bitbucket", b"launchpad:github-token:v1"):
        with pytest.raises(GithubTokenCryptoError):
            open_token(sealed, keys, aad=wrong)


@pytest.mark.django_db
def test_connections_list_has_no_token_material(user, gitlab):
    from api.views.source_providers import source_connections

    gitlab_connected(user, gitlab)
    response = call(source_connections, user)

    assert response.status_code == 200
    [row] = response.data["connections"]
    assert set(row) == {"provider", "base_url", "account_label", "created_at", "applications", "status", "auth"}
    assert GITLAB_TOKEN not in json.dumps(response.data)


@pytest.mark.django_db
def test_connections_name_the_applications_that_deploy_from_each_host(user, gitlab):
    from api.views.source_providers import source_connections

    gitlab_connected(user, gitlab)
    live = make_app(user, "gitlab", f"{gitlab.base}/group/live")
    paused = make_app(user, "gitlab", f"{gitlab.base}/group/paused", auto_deploy_paused=True)
    make_app(user, "gitlab", "https://other.example.com/group/elsewhere")
    make_app(user, "bitbucket", "https://bitbucket.org/ws/repo")

    [row] = call(source_connections, user).data["connections"]

    assert row["applications"] == sorted(
        [{"id": str(live.id), "name": live.name, "auto_deploy": True},
         {"id": str(paused.id), "name": paused.name, "auto_deploy": False}],
        key=lambda a: a["name"],
    )


GITHUB_OAUTH_TOKEN = "gho_" + "t" * 36


def github_linked(user, token=GITHUB_OAUTH_TOKEN):
    from shared.crypto.github_token import seal

    user.metadata = {"github": {"id": "7001", "username": "octo-link", "token": seal(token, django_settings.GITHUB_TOKEN_ENCRYPTION_KEYS)}}
    user.save(update_fields=["metadata"])


@pytest.mark.django_db
def test_connections_report_github_from_the_account_beside_the_token_providers(user, gitlab):
    from api.views.source_providers import source_connections

    github_linked(user)
    gitlab_connected(user, gitlab)
    response = call(source_connections, user)

    rows = {row["provider"]: row for row in response.data["connections"]}
    assert list(rows) == ["github", "gitlab"]
    assert rows["github"]["account_label"] == "octo-link"
    assert set(rows["github"]) == set(rows["gitlab"])
    assert GITHUB_OAUTH_TOKEN not in json.dumps(response.data)


@pytest.mark.django_db
def test_github_is_not_connected_without_a_usable_token(user):
    from api.views.source_providers import source_connections

    assert call(source_connections, user).data["connections"] == []
    user.metadata = {"github": {"id": "7001", "username": "octo-link"}}
    user.save(update_fields=["metadata"])
    assert call(source_connections, user).data["connections"] == []
    user.metadata = {"github": {"id": "7001", "username": "octo-link", "token": "enc:v1:bogus:AAAA"}}
    user.save(update_fields=["metadata"])
    assert call(source_connections, user).data["connections"] == []


@pytest.mark.django_db
def test_with_the_flag_off_only_github_is_listed(user, gitlab, settings):
    from api.views.source_providers import source_connections

    github_linked(user)
    gitlab_connected(user, gitlab)
    settings.SOURCE_PROVIDERS_ENABLED = False
    rows = call(source_connections, user).data["connections"]

    assert [row["provider"] for row in rows] == ["github"]


@pytest.mark.django_db
def test_github_cannot_be_connected_with_a_pasted_token(user):
    response = connect(user, "github", "ghp_" + "p" * 36)

    assert response.status_code == 400
    assert response.data["code"] == "connect_with_oauth"


@pytest.mark.django_db
def test_reconnecting_replaces_the_token_and_disconnect_removes_it(user, gitlab):
    from api.models.source_credential import SourceCredential
    from api.views.source_providers import source_connection

    gitlab_connected(user, gitlab)
    before = SourceCredential.objects.get(user=user).sealed_token
    gitlab_connected(user, gitlab)
    assert SourceCredential.objects.filter(user=user).count() == 1
    assert SourceCredential.objects.get(user=user).sealed_token != before

    response = call(source_connection, user, "delete", path=f"/x/?base_url={gitlab.base}", provider="gitlab")
    assert response.status_code == 204
    assert SourceCredential.objects.filter(user=user).count() == 0


@pytest.mark.django_db
def test_connect_refuses_a_token_the_provider_rejects(user, gitlab):
    response = connect(user, "gitlab", "glpat-wrong", base_url=gitlab.base)

    assert response.status_code == 400 and response.data["code"] == "invalid_token"
    assert "glpat-wrong" not in json.dumps(response.data)


@pytest.mark.django_db
def test_connect_names_the_scopes_a_token_lacks(user, gitlab):
    gitlab.scopes = ["read_user"]

    response = connect(user, "gitlab", GITLAB_TOKEN, base_url=gitlab.base)

    assert response.status_code == 400 and response.data["code"] == "missing_scopes"
    assert "read_api" in response.data["error"] and "read_repository" in response.data["error"]


@pytest.mark.django_db
def test_connect_rejects_empty_and_odd_tokens(user):
    assert connect(user, "gitlab", "  ").data["code"] == "invalid_token"
    assert connect(user, "gitlab", "has space inside").data["code"] == "invalid_token"
    assert connect(user, "gitlab", "x" * 5000).data["code"] == "invalid_token"


@pytest.mark.django_db
def test_flag_off_hides_gitlab_and_bitbucket(user, settings):
    from api.views.source_providers import source_repositories

    settings.SOURCE_PROVIDERS_ENABLED = False

    assert connect(user, "gitlab", GITLAB_TOKEN).status_code == 404
    assert connect(user, "bitbucket", BITBUCKET_TOKEN).data["code"] == "source_provider_disabled"
    assert call(source_repositories, user, provider="gitlab").status_code == 404


@pytest.mark.django_db
def test_create_application_rejects_a_disabled_provider_and_a_foreign_url(settings):
    from api.serializers.application import ApplicationCreateSerializer

    base = {"name": "shop", "infrastructure_id": str(uuid.uuid4()), "project_remote_url": "https://gitlab.com/acme/shop"}
    settings.SOURCE_PROVIDERS_ENABLED = False
    off = ApplicationCreateSerializer(data={**base, "source_provider": "gitlab"})
    assert not off.is_valid() and "source_provider" in off.errors

    settings.SOURCE_PROVIDERS_ENABLED = True
    on = ApplicationCreateSerializer(data={**base, "source_provider": "gitlab"})
    assert on.is_valid(), on.errors
    wrong = ApplicationCreateSerializer(data={**base, "source_provider": "bitbucket"})
    assert not wrong.is_valid() and "project_remote_url" in wrong.errors
    default = ApplicationCreateSerializer(data=base)
    assert not default.is_valid() and "Only GitHub" in str(default.errors["project_remote_url"])


# ── browsing ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_gitlab_repositories_listing(user, gitlab):
    from api.views.source_providers import source_repositories

    gitlab_connected(user, gitlab)
    response = call(source_repositories, user, provider="gitlab")

    assert response.status_code == 200
    first, second = response.data["repositories"]
    assert first == {"full_name": "acme/shop", "html_url": f"{gitlab.base}/acme/shop", "default_branch": "main",
                     "private": True, "description": "Shop", "pushed_at": "2026-12-01T10:00:00.000Z"}
    assert second["full_name"] == "acme/tools/cli" and second["private"] is False and second["description"] == ""
    [listing] = gitlab.calls("GET", "/api/v4/projects")[-1:]
    assert listing["query"]["membership"] == ["true"]


GITHUB_REPO = {"full_name": "octo/site", "html_url": "https://github.com/octo/site", "default_branch": "main",
               "private": False, "description": "Site", "pushed_at": "2026-12-20T10:00:00Z"}


def merged(user, query=""):
    from api.views.source_providers import all_source_repositories

    return call(all_source_repositories, user, path=f"/x/?q={query}" if query else "/x/")


@pytest.mark.django_db
def test_merged_listing_labels_every_connected_source(user, gitlab, monkeypatch):
    github_linked(user)
    gitlab_connected(user, gitlab)
    asked = []
    monkeypatch.setattr("api.sources.github.github_repos.list_repositories",
                        lambda u, token, q: asked.append((token, q)) or [GITHUB_REPO])

    response = merged(user, "s")

    assert response.status_code == 200 and response.data["errors"] == [] and response.data["sources"] == 2
    rows = {r["full_name"]: (r["source"], r["source_label"]) for r in response.data["repositories"]}
    assert rows == {"octo/site": ("github", "GitHub"), "acme/shop": ("gitlab", "GitLab"),
                    "acme/tools/cli": ("gitlab", "GitLab")}
    assert response.data["repositories"][0]["full_name"] == "octo/site"
    assert asked == [(GITHUB_OAUTH_TOKEN, "s")]
    assert GITHUB_OAUTH_TOKEN not in json.dumps(response.data)


@pytest.mark.django_db
def test_a_failing_source_becomes_an_error_row_and_the_others_still_list(user, gitlab, monkeypatch):
    from api.sources.port import SourceLookupError

    github_linked(user)
    gitlab_connected(user, gitlab)

    def rate_limited(u, token, q):
        raise SourceLookupError("github_rate_limited", "GitHub is rate limiting this account.", 429)

    monkeypatch.setattr("api.sources.github.github_repos.list_repositories", rate_limited)

    response = merged(user)

    assert response.status_code == 200
    assert {r["source"] for r in response.data["repositories"]} == {"gitlab"}
    [error] = response.data["errors"]
    assert (error["source"], error["code"], error["source_label"]) == ("github", "github_rate_limited", "GitHub")


@pytest.mark.django_db
def test_an_unexpected_failure_in_one_source_does_not_hide_the_rest(user, gitlab, monkeypatch):
    github_linked(user)
    gitlab_connected(user, gitlab)

    def boom(u, token, q):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr("api.sources.github.github_repos.list_repositories", boom)

    response = merged(user)

    assert len(response.data["repositories"]) == 2
    assert response.data["errors"][0]["code"] == "source_error"
    assert "exploded" not in json.dumps(response.data)


@pytest.mark.django_db
def test_merged_listing_with_nothing_connected_is_empty(user):
    response = merged(user)

    assert response.data == {"repositories": [], "errors": [], "sources": 0}


@pytest.mark.django_db
def test_listing_without_a_connection_says_to_connect(user):
    from api.views.source_providers import source_repositories

    response = call(source_repositories, user, provider="gitlab")

    assert response.status_code == 409 and response.data["code"] == "source_not_connected"


@pytest.mark.django_db
def test_a_revoked_gitlab_token_says_to_reconnect(user, gitlab):
    from api.sources import credentials
    from api.views.source_providers import source_repositories

    credentials.save(user, "gitlab", gitlab.base, "glpat-revoked", "alice")
    response = call(source_repositories, user, provider="gitlab")

    assert response.status_code == 409 and response.data["code"] == "source_token_invalid"


@pytest.mark.django_db
def test_gitlab_repository_info_detects_the_dockerfile(user, gitlab):
    from api.views.source_providers import source_repository_info

    gitlab_connected(user, gitlab)
    request = APIRequestFactory().get("/x/", {"url": f"{gitlab.base}/acme/shop"})
    force_authenticate(request, user=user)
    response = source_repository_info(request, provider="gitlab")

    assert response.status_code == 200, response.data
    assert response.data["full_name"] == "acme/shop" and response.data["default_branch"] == "main"
    assert response.data["dockerfiles"] == ["Dockerfile", "api/Dockerfile"]
    assert response.data["dockerfile_path"] == "Dockerfile" and response.data["port"] == 3000
    assert response.data["suggested_name"] == "shop"


@pytest.mark.django_db
def test_gitlab_repository_info_for_a_missing_branch_and_a_bad_url(user, gitlab):
    from api.views.source_providers import source_repository_info

    gitlab_connected(user, gitlab)
    for params, code in (({"url": f"{gitlab.base}/acme/shop", "branch": "nope"}, "branch_not_found"),
                         ({"url": f"{gitlab.base}/acme/ghost"}, "repo_not_found"),
                         ({"url": "ftp://x/y"}, "invalid_repository_url")):
        request = APIRequestFactory().get("/x/", params)
        force_authenticate(request, user=user)
        response = source_repository_info(request, provider="gitlab")
        assert response.data["code"] == code
        if code == "branch_not_found":
            assert "no commits yet" in response.data["error"]


@pytest.mark.django_db
def test_bitbucket_listing_and_inspection(user, bitbucket):
    from api.views.source_providers import source_repositories, source_repository_info

    bitbucket_connected(user)
    listing = call(source_repositories, user, provider="bitbucket")
    assert listing.data["repositories"] == [{
        "full_name": "acme/shop", "html_url": "https://bitbucket.org/acme/shop", "default_branch": "main",
        "private": True, "description": "Shop", "pushed_at": "2026-12-01T10:00:00.000000+00:00",
    }]
    request = APIRequestFactory().get("/x/", {"url": f"{bitbucket.base}/acme/shop"})
    force_authenticate(request, user=user)
    info = source_repository_info(request, provider="bitbucket")
    assert info.status_code == 200, info.data
    assert info.data["dockerfiles"] == ["Dockerfile", "api/Dockerfile"] and info.data["port"] == 3000


@pytest.mark.django_db
def test_bitbucket_api_token_with_an_email_uses_basic_auth(user, bitbucket):
    from api.views.source_providers import source_connection

    response = call(source_connection, user, "put", data={"token": "atatt-xyz", "username": "me@example.com"},
                    provider="bitbucket")

    assert response.status_code == 400
    sent = bitbucket.requests[0]["headers"]["authorization"]
    assert sent == "Basic " + base64.b64encode(b"me@example.com:atatt-xyz").decode()
    assert "atatt-xyz" not in json.dumps(response.data)


# ── building ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_gitlab_resolves_and_downloads_the_archive_the_builders_use(user, gitlab, tmp_path):
    from api.builds.port import tarball_top_dir
    from api.sources.fetch import fetch_source_tarball, resolve_commit_sha

    gitlab_connected(user, gitlab)
    app = make_app(user, "gitlab", f"{gitlab.base}/acme/shop")

    assert resolve_commit_sha(app) == SHA
    path = fetch_source_tarball(app, SHA, tmp_path / "source.tar.gz")

    with tarfile.open(path) as tar:
        assert "Dockerfile" in {m.name.split("/", 1)[1] for m in tar.getmembers()}
    assert tarball_top_dir(path).startswith("shop-")
    archive = gitlab.calls("GET", "/api/v4/projects/acme/shop/repository/archive")[-1]
    assert archive["query"]["sha"] == [SHA] and archive["headers"]["authorization"] == f"Bearer {GITLAB_TOKEN}"


@pytest.mark.django_db
def test_gitlab_unknown_branch_and_bad_sha_are_clear_errors(user, gitlab, tmp_path):
    from api.sources.fetch import fetch_source_tarball, resolve_commit_sha
    from api.sources.port import SourceFetchError

    gitlab_connected(user, gitlab)
    app = make_app(user, "gitlab", f"{gitlab.base}/acme/shop", branch="ghost")

    with pytest.raises(SourceFetchError, match="ghost"):
        resolve_commit_sha(app)
    with pytest.raises(SourceFetchError, match="40 lowercase hex"):
        fetch_source_tarball(app, "not-a-sha", tmp_path / "x.tar.gz")


@pytest.mark.django_db
def test_an_oversized_archive_is_cut_off_and_removed(user, gitlab, tmp_path, monkeypatch):
    from api.sources.fetch import fetch_source_tarball
    from api.sources.port import SourceFetchError

    gitlab_connected(user, gitlab)
    app = make_app(user, "gitlab", f"{gitlab.base}/acme/shop")
    monkeypatch.setenv("PLATFORM_BUILDER_SOURCE_MAX_BYTES", "1000")
    gitlab.big_archive_bytes = 50_000
    dest = tmp_path / "big.tar.gz"

    with pytest.raises(SourceFetchError, match="cap"):
        fetch_source_tarball(app, SHA, dest)
    assert not dest.exists()


@pytest.mark.django_db
def test_bitbucket_resolves_and_downloads_the_archive(user, bitbucket, tmp_path):
    from api.sources.fetch import fetch_source_tarball, resolve_commit_sha

    bitbucket_connected(user)
    app = make_app(user, "bitbucket", f"{bitbucket.base}/acme/shop")

    assert resolve_commit_sha(app) == SHA
    path = fetch_source_tarball(app, SHA, tmp_path / "source.tar.gz")

    with tarfile.open(path) as tar:
        assert any(m.name.endswith("/Dockerfile") for m in tar.getmembers())
    archive = bitbucket.calls("GET", "/acme/shop/get/")[-1]
    assert archive["path"].endswith(f"{SHA}.tar.gz") and archive["headers"]["authorization"] == f"Bearer {BITBUCKET_TOKEN}"


@pytest.mark.django_db
def test_demo_mode_builds_without_any_provider(user, monkeypatch, tmp_path):
    from api.sources import lookup
    from api.sources.fetch import fetch_source_tarball, resolve_commit_sha

    monkeypatch.setattr(lookup, "app_config", SimpleNamespace(mode="dev"))
    app = make_app(user, "gitlab", "https://gitlab.com/acme/shop")

    sha = resolve_commit_sha(app)
    assert len(sha) == 40 and tarfile.is_tarfile(fetch_source_tarball(app, sha, tmp_path / "d.tar.gz"))
    assert connect(user, "gitlab", "demo-token").data["account_label"] == "demo-user"


# ── SSRF ─────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
@pytest.mark.parametrize("base_url", [
    "http://gitlab.example.com", "https://169.254.169.254", "https://127.0.0.1", "https://localhost",
    "https://10.1.2.3", "https://[::1]", "https://user:pw@gitlab.example.com", "https://gitlab.example.com/sub",
    "https://[::ffff:10.0.0.1]",
])
def test_connect_refuses_hosts_that_are_not_public_https(user, base_url):
    response = connect(user, "gitlab", GITLAB_TOKEN, base_url=base_url)

    assert response.status_code == 400 and response.data["code"] == "base_url_not_allowed", response.data


@pytest.mark.django_db
def test_a_name_that_resolves_to_a_private_address_is_refused(user, monkeypatch):
    import socket

    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kw: [(2, 1, 6, "", ("10.0.0.7", 443))])

    response = connect(user, "gitlab", GITLAB_TOKEN, base_url="https://gitlab.corp.example")

    assert response.data["code"] == "base_url_not_allowed" and "private or reserved" in response.data["error"]


@pytest.mark.django_db
def test_a_name_with_one_private_answer_among_public_ones_is_refused(user, monkeypatch):
    import socket

    answers = [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("169.254.169.254", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kw: answers)

    assert connect(user, "gitlab", GITLAB_TOKEN, base_url="https://rebind.example").data["code"] == "base_url_not_allowed"


@pytest.mark.django_db
def test_a_redirect_to_a_private_address_is_not_followed(user, monkeypatch, tmp_path):
    import socket

    from api.sources import credentials, safe_http
    from api.sources.fetch import fetch_source_tarball
    from api.sources.port import SourceFetchError

    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kw: [(2, 1, 6, "", ("93.184.216.34", 443))])
    credentials.save(user, "gitlab", "https://gitlab.example.com", GITLAB_TOKEN, "alice")
    app = make_app(user, "gitlab", "https://gitlab.example.com/acme/shop")
    seen = []

    class Redirecting:
        def request(self, method, url, **kw):
            seen.append((url, kw["headers"]))
            response = MagicMock(status_code=302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
            return response

    monkeypatch.setattr(safe_http, "_session", lambda: Redirecting())

    with pytest.raises(SourceFetchError, match="https"):
        fetch_source_tarball(app, SHA, tmp_path / "x.tar.gz")
    assert len(seen) == 1


@pytest.mark.django_db
def test_credentials_do_not_follow_a_redirect_to_another_host(monkeypatch):
    import socket

    from api.sources import safe_http

    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kw: [(2, 1, 6, "", ("93.184.216.34", 443))])
    seen = []

    class Hops:
        def request(self, method, url, **kw):
            seen.append((url, dict(kw["headers"])))
            if len(seen) == 1:
                return MagicMock(status_code=302, headers={"Location": "https://objects.example.net/blob"})
            return MagicMock(status_code=200, headers={})

    monkeypatch.setattr(safe_http, "_session", lambda: Hops())

    safe_http.request("GET", "https://bitbucket.org/a/b/get/x.tar.gz", headers={"Authorization": "Bearer t"})

    assert seen[0][1]["Authorization"] == "Bearer t" and "Authorization" not in seen[1][1]


# ── webhooks ─────────────────────────────────────────────────────────────────────────────────


class FakeRedis:
    def __init__(self):
        self.keys = set()

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.keys:
            return None
        self.keys.add(key)
        return True

    def delete(self, key):
        self.keys.discard(key)


@pytest.fixture
def queue():
    redis = FakeRedis()
    with patch("api.views.application.DeploymentQueue") as app_queue, \
         patch("api.views.pr_preview_webhook.DeploymentQueue") as webhook_queue:
        app_queue.get_redis.return_value = redis
        webhook_queue.get_redis.return_value = redis
        yield app_queue.enqueue_deployment


def gitlab_delivery(app, payload, token=None, event="Push Hook", provider="gitlab"):
    from api.views.application import application_source_webhook

    request = APIRequestFactory().post(
        f"/api/v1/webhooks/{provider}/{app.id}/", data=json.dumps(payload).encode(), content_type="application/json",
        HTTP_X_GITLAB_TOKEN=app.github_webhook_secret if token is None else token, HTTP_X_GITLAB_EVENT=event,
    )
    return application_source_webhook(request, provider=provider, app_id=str(app.id))


def push_payload(ref="refs/heads/main", after=SHA):
    return {"object_kind": "push", "ref": ref, "before": "0" * 40, "after": after, "checkout_sha": after,
            "project": {"id": 42, "path_with_namespace": "acme/shop"}}


@pytest.mark.django_db
def test_gitlab_webhook_push_deploys_the_tracked_branch(user, queue):
    app = make_app(user, "gitlab", "https://gitlab.com/acme/shop")

    response = gitlab_delivery(app, push_payload())

    assert response.status_code == 202
    queue.assert_called_once_with(str(app.id), str(app.infrastructure_id), source="webhook")
    app.refresh_from_db()
    assert app.project_commit_hash == SHA and app.last_webhook_result == "deployed"


@pytest.mark.django_db
def test_gitlab_webhook_rejects_a_wrong_token(user, queue):
    app = make_app(user, "gitlab", "https://gitlab.com/acme/shop")

    for token in ("wrong", "", app.github_webhook_secret + "x", "é" * 4):
        assert gitlab_delivery(app, push_payload(), token=token).status_code == 401
    request = APIRequestFactory().post(f"/api/v1/webhooks/gitlab/{app.id}/", data=b"{}", content_type="application/json",
                                       HTTP_X_GITLAB_EVENT="Push Hook")
    from api.views.application import application_source_webhook

    assert application_source_webhook(request, provider="gitlab", app_id=str(app.id)).status_code == 401
    queue.assert_not_called()


@pytest.mark.django_db
def test_gitlab_webhook_compares_the_token_in_constant_time(user):
    import inspect

    from api.sources.gitlab import GitLabSource

    assert "compare_digest" in inspect.getsource(GitLabSource.verify_signature)


@pytest.mark.django_db
def test_gitlab_webhook_replay_is_a_duplicate(user, queue):
    app = make_app(user, "gitlab", "https://gitlab.com/acme/shop")

    assert gitlab_delivery(app, push_payload()).status_code == 202
    replay = gitlab_delivery(app, push_payload())

    assert replay.status_code == 200 and replay.data["status"] == "duplicate"
    queue.assert_called_once()


@pytest.mark.django_db
def test_gitlab_webhook_ignores_other_branches_deletions_tags_and_other_events(user, queue):
    app = make_app(user, "gitlab", "https://gitlab.com/acme/shop")

    other = gitlab_delivery(app, push_payload(ref="refs/heads/dev", after=OTHER_SHA))
    assert other.data["status"] == "ignored" and "refs/heads/dev" in other.data["reason"]
    deleted = gitlab_delivery(app, push_payload(after="0" * 40))
    assert deleted.data["reason"] == "branch deleted"
    tag = gitlab_delivery(app, {"object_kind": "tag_push"}, event="Tag Push Hook")
    assert tag.data == {"status": "ignored", "event": "Tag Push Hook"}
    queue.assert_not_called()


@pytest.mark.django_db
def test_a_gitlab_secret_does_not_open_the_github_or_bitbucket_routes(user, queue):
    app = make_app(user, "gitlab", "https://gitlab.com/acme/shop")

    assert gitlab_delivery(app, push_payload(), provider="bitbucket").status_code == 401
    from api.views.application import application_github_webhook

    body = json.dumps({"ref": "refs/heads/main"}).encode()
    sig = "sha256=" + hmac.new(app.github_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    request = APIRequestFactory().post("/x/", data=body, content_type="application/json",
                                       HTTP_X_GITHUB_EVENT="push", HTTP_X_HUB_SIGNATURE_256=sig)
    assert application_github_webhook(request, app_id=str(app.id)).status_code == 401
    queue.assert_not_called()


def bitbucket_delivery(app, payload, event="repo:push", good_sig=True, secret=None):
    from api.views.application import application_source_webhook

    body = json.dumps(payload).encode()
    digest = hmac.new((secret or app.github_webhook_secret).encode(), body, hashlib.sha256).hexdigest()
    request = APIRequestFactory().post(
        f"/api/v1/webhooks/bitbucket/{app.id}/", data=body, content_type="application/json",
        HTTP_X_EVENT_KEY=event, HTTP_X_HUB_SIGNATURE=("sha256=" + (digest if good_sig else "0" * 64)),
        HTTP_X_REQUEST_UUID=str(uuid.uuid4()),
    )
    return application_source_webhook(request, provider="bitbucket", app_id=str(app.id))


def bitbucket_push(name="main", sha=SHA):
    return {"push": {"changes": [{"new": {"type": "branch", "name": name, "target": {"hash": sha}},
                                  "old": {"type": "branch", "name": name}}]},
            "repository": {"full_name": "acme/shop"}}


@pytest.mark.django_db
def test_bitbucket_webhook_push_deploys_and_replay_is_a_duplicate(user, queue):
    app = make_app(user, "bitbucket", "https://bitbucket.org/acme/shop")

    assert bitbucket_delivery(app, bitbucket_push()).status_code == 202
    assert bitbucket_delivery(app, bitbucket_push()).data["status"] == "duplicate"
    queue.assert_called_once()
    app.refresh_from_db()
    assert app.project_commit_hash == SHA


@pytest.mark.django_db
def test_bitbucket_webhook_rejects_a_bad_signature(user, queue):
    app = make_app(user, "bitbucket", "https://bitbucket.org/acme/shop")

    assert bitbucket_delivery(app, bitbucket_push(), good_sig=False).status_code == 401
    assert bitbucket_delivery(app, bitbucket_push(), secret="another-secret").status_code == 401
    queue.assert_not_called()


@pytest.mark.django_db
def test_bitbucket_webhook_picks_the_tracked_branch_among_changes_and_ignores_deletions(user, queue):
    app = make_app(user, "bitbucket", "https://bitbucket.org/acme/shop")
    multi = {"push": {"changes": [
        {"new": {"type": "branch", "name": "dev", "target": {"hash": OTHER_SHA}}},
        {"new": {"type": "branch", "name": "main", "target": {"hash": SHA}}},
        {"new": {"type": "tag", "name": "v1", "target": {"hash": SHA}}},
    ]}}
    assert bitbucket_delivery(app, multi).status_code == 202
    deleted = {"push": {"changes": [{"new": None, "old": {"type": "branch", "name": "main"}}]}}
    assert bitbucket_delivery(app, deleted).data["reason"] == "branch deleted"
    assert bitbucket_delivery(app, {}, event="repo:fork").data["status"] == "ignored"
    assert bitbucket_delivery(app, {}, event="diagnostics:ping").data["status"] == "pong"


# ── previews ─────────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def previews_on(settings):
    settings.PREVIEW_DEPLOYMENTS_ENABLED = True
    settings.PREVIEW_DEPLOYMENTS_MAX_CEILING = 10
    settings.PREVIEW_DEPLOYMENTS_TTL_HOURS = 72


@pytest.fixture
def preview_effects(queue):
    with patch("api.services.pr_preview_service.DeploymentQueue"), \
         patch("api.services.pr_preview_service.charge_preview_quota"), \
         patch("api.services.pr_preview_service.ApplicationEventProducer"), \
         patch("api.services.application_service.ApplicationEventProducer"), \
         patch("api.services.application_service.DeploymentQueue"), \
         patch("api.services.application_service.DeploymentLock") as lock, \
         patch("api.services.custom_domain_routing.detach_custom_domains_for_application", return_value=[]), \
         patch("api.services.custom_domain_routing.notify_infrastructure_service_of_deleted_application"):
        lock.return_value.acquire.return_value = True
        yield


def merge_request(action="open", sha=SHA, source_id=42, target_id=42, source="acme/shop", oldrev=None, state="opened"):
    attrs = {"iid": 5, "title": "Add x", "action": action, "state": state, "source_branch": "feature/x",
             "target_branch": "main", "source_project_id": source_id, "target_project_id": target_id,
             "last_commit": {"id": sha}, "source": {"path_with_namespace": source}}
    if oldrev:
        attrs["oldrev"] = oldrev
    return {"object_kind": "merge_request", "object_attributes": attrs, "project": {"path_with_namespace": "acme/shop"}}


@pytest.mark.django_db
def test_gitlab_merge_request_opens_a_preview_and_closing_removes_it(user, queue, previews_on, preview_effects):
    from api.models.pr_preview import PullRequestPreview

    app = make_app(user, "gitlab", "https://gitlab.com/acme/shop", preview_deployments=True)

    opened = gitlab_delivery(app, merge_request(), event="Merge Request Hook")
    assert opened.status_code == 202, opened.data
    [preview] = PullRequestPreview.objects.filter(parent=app).select_related("application")
    assert preview.pr_url == "https://gitlab.com/acme/shop/-/merge_requests/5"
    assert preview.application.source_provider == "gitlab"
    assert (preview.application.project_branch, preview.application.project_commit_hash) == ("feature/x", SHA)

    edit = gitlab_delivery(app, merge_request(action="update"), event="Merge Request Hook")
    assert edit.data["status"] == "ignored"
    assert PullRequestPreview.objects.filter(parent=app).count() == 1

    closed = gitlab_delivery(app, merge_request(action="close", state="closed"), event="Merge Request Hook")
    assert closed.status_code == 200
    assert PullRequestPreview.objects.filter(parent=app).count() == 0


@pytest.mark.django_db
def test_gitlab_merge_request_from_a_fork_is_ignored(user, queue, previews_on, preview_effects):
    app = make_app(user, "gitlab", "https://gitlab.com/acme/shop", preview_deployments=True)

    response = gitlab_delivery(app, merge_request(source_id=99, source="mallory/shop"), event="Merge Request Hook")

    assert response.data["status"] == "ignored" and "fork" in response.data["reason"]


@pytest.mark.django_db
def test_bitbucket_pull_request_with_a_short_hash_is_resolved_and_previewed(user, bitbucket, queue, previews_on, preview_effects):
    from api.models.pr_preview import PullRequestPreview

    bitbucket_connected(user)
    app = make_app(user, "bitbucket", f"{bitbucket.base}/acme/shop", preview_deployments=True)
    repo = {"full_name": "acme/shop", "uuid": "{r1}"}
    payload = {"pullrequest": {
        "id": 3, "title": "Add x", "state": "OPEN",
        "source": {"branch": {"name": "main"}, "commit": {"hash": SHA[:12]}, "repository": repo},
        "destination": {"branch": {"name": "main"}, "commit": {"hash": "d" * 12}, "repository": repo},
    }}

    response = bitbucket_delivery(app, payload, event="pullrequest:created")

    assert response.status_code == 202, response.data
    [preview] = PullRequestPreview.objects.filter(parent=app).select_related("application")
    assert preview.application.project_commit_hash == SHA
    assert preview.pr_url == f"{bitbucket.base}/acme/shop/pull-requests/3"


# ── registering the webhook ──────────────────────────────────────────────────────────────────


def rotate(user, app):
    from api.views.application import application_rotate_webhook_secret

    with patch("api.views.application.orgs_enabled", return_value=False):
        request = APIRequestFactory().post("/x/")
        force_authenticate(request, user=user)
        return application_rotate_webhook_secret(request, app_id=str(app.id))


@pytest.mark.django_db
def test_gitlab_webhook_is_registered_on_rotate_and_replaced_on_the_next(user, gitlab, settings):
    settings.PUBLIC_GATEWAY_URL = "https://launchpad.example"
    gitlab_connected(user, gitlab)
    app = make_app(user, "gitlab", f"{gitlab.base}/acme/shop")

    first = rotate(user, app)

    assert first.status_code == 200 and first.data["registered"] is True and first.data["provider"] == "gitlab"
    assert first.data["webhook_url"] == f"https://launchpad.example/api/webhooks/gitlab/{app.id}"
    hook = gitlab.hooks["77"]
    assert hook["token"] == first.data["secret"] and hook["url"] == first.data["webhook_url"]
    assert hook["push_events"] is True and hook["enable_ssl_verification"] is True
    app.refresh_from_db()
    assert app.metadata["source_webhook_id"] == "77"

    second = rotate(user, app)
    assert len(gitlab.calls("DELETE", "/api/v4/projects/acme/shop/hooks/77")) == 1
    assert gitlab.hooks["77"]["token"] == second.data["secret"] != first.data["secret"]


@pytest.mark.django_db
def test_without_a_connection_the_user_gets_the_manual_url_and_secret(user, settings):
    settings.PUBLIC_GATEWAY_URL = "https://launchpad.example"
    app = make_app(user, "gitlab", "https://gitlab.com/acme/shop")

    response = rotate(user, app)

    assert response.data["registered"] is False and response.data["secret"]
    assert "Secret token" in response.data["instructions"]


@pytest.mark.django_db
def test_bitbucket_webhook_is_registered_with_a_secret_and_the_pull_request_events(user, bitbucket, settings):
    settings.PUBLIC_GATEWAY_URL = "https://launchpad.example"
    bitbucket_connected(user)
    app = make_app(user, "bitbucket", f"{bitbucket.base}/acme/shop")

    response = rotate(user, app)

    assert response.data["registered"] is True
    hook = bitbucket.hooks["{hook-1}"]
    assert hook["secret"] == response.data["secret"] and hook["active"] is True
    assert "repo:push" in hook["events"] and "pullrequest:updated" in hook["events"]


@pytest.mark.django_db
def test_deleting_an_application_removes_the_registered_webhook(user, gitlab, settings):
    from api.services.source_webhook_registration import remove_registered_webhook

    settings.PUBLIC_GATEWAY_URL = "https://launchpad.example"
    gitlab_connected(user, gitlab)
    app = make_app(user, "gitlab", f"{gitlab.base}/acme/shop")
    rotate(user, app)
    app.refresh_from_db()

    remove_registered_webhook(app)

    assert gitlab.hooks == {}
    app.refresh_from_db()
    assert "source_webhook_id" not in (app.metadata or {})
