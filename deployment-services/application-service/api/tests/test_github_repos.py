"""The repository picker's backend (api/services/github_repos.py, api/views/github_repos.py).

Real path: the GitHub calls go through the same client seam as the build's source fetch, stubbed
here. Dev/demo path: a fixed list and a fixed inspection, so the demo stack and the browser suite
get a working picker without GitHub.
"""
import base64
import uuid
from types import SimpleNamespace

import pytest
from aws import github_source
from rest_framework.test import APIRequestFactory, force_authenticate

from api.services import github_repos
from api.services.github_repos import (
    GithubLookupError,
    inspect_repository,
    list_repositories,
    parse_exposed_port,
)
from api.views.github_repos import github_repositories, github_repository_info

TOKEN = "ghp_test_token"


class _Resp:
    def __init__(self, status_code=200, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data
        self.text = text

    def json(self):
        return self._json


class _Client:
    """Answers GET by path prefix; records calls so the test can check the token travels in a header."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, path, **kwargs):
        self.calls.append((path, kwargs))
        for prefix, resp in self.routes:
            if path.startswith(prefix):
                return resp
        return _Resp(404, {"message": "Not Found"})


@pytest.fixture(autouse=True)
def prod_mode(monkeypatch):
    monkeypatch.setattr(github_repos, "app_config", SimpleNamespace(mode="prod"))


@pytest.fixture
def dev_mode(monkeypatch):
    monkeypatch.setattr(github_repos, "app_config", SimpleNamespace(mode="dev"))


def _use(monkeypatch, client):
    monkeypatch.setattr(github_source, "_github_client", lambda: client)
    return client


def _dockerfile(port):
    return base64.b64encode(f"FROM python:3.12\nEXPOSE {port}\nCMD [\"app\"]\n".encode()).decode()


# ── listing ───────────────────────────────────────────────────────────────────

def test_list_filters_by_name_and_keeps_github_order(monkeypatch):
    client = _use(monkeypatch, _Client([("/user/repos", _Resp(200, [
        {"full_name": "acme/storefront", "html_url": "https://github.com/acme/storefront", "default_branch": "main", "private": True, "description": "shop", "pushed_at": "2026-12-10T00:00:00Z"},
        {"full_name": "acme/orders-api", "html_url": "https://github.com/acme/orders-api", "default_branch": "develop", "private": False, "description": None, "pushed_at": "2026-12-09T00:00:00Z"},
    ]))]))
    repos = list_repositories(SimpleNamespace(), TOKEN, "")
    assert [r["full_name"] for r in repos] == ["acme/storefront", "acme/orders-api"]
    assert repos[1]["default_branch"] == "develop" and repos[1]["description"] == ""
    assert list_repositories(SimpleNamespace(), TOKEN, "ORDER")[0]["full_name"] == "acme/orders-api"
    path, kwargs = client.calls[0]
    assert path == "/user/repos"
    assert kwargs["headers"]["Authorization"] == f"token {TOKEN}"
    assert kwargs["params"]["sort"] == "pushed"
    assert TOKEN not in path


def test_list_without_token_is_a_clear_409():
    with pytest.raises(GithubLookupError) as e:
        list_repositories(SimpleNamespace(), None, "")
    assert e.value.code == "github_not_connected" and e.value.status == 409


def test_list_maps_github_401_and_rate_limit(monkeypatch):
    _use(monkeypatch, _Client([("/user/repos", _Resp(401, {}))]))
    with pytest.raises(GithubLookupError) as e:
        list_repositories(SimpleNamespace(), TOKEN)
    assert e.value.code == "github_token_invalid" and e.value.status == 409
    _use(monkeypatch, _Client([("/user/repos", _Resp(403, {}, text="API rate limit exceeded"))]))
    with pytest.raises(GithubLookupError) as e:
        list_repositories(SimpleNamespace(), TOKEN)
    assert e.value.code == "github_rate_limited" and e.value.status == 429


def test_list_in_dev_mode_needs_no_token_and_uses_the_github_login(dev_mode):
    user = SimpleNamespace(metadata={"github": {"username": "aklamaash"}})
    repos = list_repositories(user, None, "")
    assert repos[0]["full_name"] == "aklamaash/hello-launchpad"
    assert list_repositories(user, None, "orders")[0]["full_name"] == "aklamaash/orders-api"


# ── inspection ────────────────────────────────────────────────────────────────

def test_inspect_finds_root_dockerfile_and_port(monkeypatch):
    client = _use(monkeypatch, _Client([
        ("/repos/acme/widgets/git/trees/main", _Resp(200, {"tree": [
            {"path": "README.md", "type": "blob"}, {"path": "Dockerfile", "type": "blob"},
            {"path": "services/api/Dockerfile", "type": "blob"}, {"path": "a/b/c/Dockerfile", "type": "blob"},
            {"path": "services", "type": "tree"},
        ]})),
        ("/repos/acme/widgets/contents/Dockerfile", _Resp(200, {"content": _dockerfile(3000)})),
        ("/repos/acme/widgets", _Resp(200, {"default_branch": "main"})),
    ]))
    info = inspect_repository(TOKEN, "https://github.com/acme/widgets")
    assert info["default_branch"] == "main" and info["branch"] == "main"
    assert info["dockerfiles"] == ["Dockerfile", "services/api/Dockerfile"]  # depth 3 is ignored
    assert info["dockerfile_path"] == "Dockerfile" and info["port"] == 3000
    assert info["suggested_name"] == "widgets"
    assert all(kwargs["headers"]["Authorization"] == f"token {TOKEN}" for _, kwargs in client.calls)


def test_inspect_names_the_variables_of_a_root_env_example_without_their_values(monkeypatch):
    example = "# app\nDATABASE_URL=postgres://user:hunter2@db/app\nexport SESSION_SECRET=\nDATABASE_URL=again\nPORT=3000\n"
    _use(monkeypatch, _Client([
        ("/repos/acme/widgets/git/trees/main", _Resp(200, {"tree": [
            {"path": "Dockerfile", "type": "blob"}, {"path": ".env.example", "type": "blob"}, {"path": "docs/.env.example", "type": "blob"},
        ]})),
        ("/repos/acme/widgets/contents/.env.example", _Resp(200, {"content": base64.b64encode(example.encode()).decode()})),
        ("/repos/acme/widgets/contents/Dockerfile", _Resp(200, {"content": _dockerfile(3000)})),
        ("/repos/acme/widgets", _Resp(200, {"default_branch": "main"})),
    ]))
    info = inspect_repository(TOKEN, "https://github.com/acme/widgets")
    assert info["env_keys"] == ["DATABASE_URL", "SESSION_SECRET", "PORT"]
    assert "hunter2" not in str(info)


def test_inspect_without_an_env_example_has_no_env_keys(monkeypatch):
    _use(monkeypatch, _Client([
        ("/repos/acme/widgets/git/trees/main", _Resp(200, {"tree": [{"path": "Dockerfile", "type": "blob"}]})),
        ("/repos/acme/widgets/contents/Dockerfile", _Resp(200, {"content": _dockerfile(3000)})),
        ("/repos/acme/widgets", _Resp(200, {"default_branch": "main"})),
    ]))
    assert inspect_repository(TOKEN, "https://github.com/acme/widgets")["env_keys"] == []


def test_inspect_prefers_plain_dockerfile_and_honours_branch(monkeypatch):
    _use(monkeypatch, _Client([
        ("/repos/acme/widgets/git/trees/release", _Resp(200, {"tree": [
            {"path": "deploy/prod.Dockerfile", "type": "blob"}, {"path": "deploy/Dockerfile", "type": "blob"},
        ]})),
        ("/repos/acme/widgets/contents/deploy/Dockerfile", _Resp(200, {"content": _dockerfile(80)})),
        ("/repos/acme/widgets", _Resp(200, {"default_branch": "main"})),
    ]))
    info = inspect_repository(TOKEN, "https://github.com/acme/widgets", "release")
    assert info["branch"] == "release"
    assert info["dockerfiles"] == ["deploy/Dockerfile", "deploy/prod.Dockerfile"]
    assert info["port"] == 80


def test_inspect_without_dockerfile_reports_none(monkeypatch):
    _use(monkeypatch, _Client([
        ("/repos/acme/widgets/git/trees/main", _Resp(200, {"tree": [{"path": "index.js", "type": "blob"}]})),
        ("/repos/acme/widgets", _Resp(200, {"default_branch": "main"})),
    ]))
    info = inspect_repository(TOKEN, "https://github.com/acme/widgets")
    assert info["dockerfiles"] == [] and info["dockerfile_path"] is None and info["port"] is None


def _vite_repo(monkeypatch, package):
    return _use(monkeypatch, _Client([
        ("/repos/acme/site/git/trees/main", _Resp(200, {"tree": [
            {"path": "package.json", "type": "blob"}, {"path": "index.html", "type": "blob"},
        ]})),
        ("/repos/acme/site/contents/package.json", _Resp(200, {"content": base64.b64encode(package.encode()).decode()})),
        ("/repos/acme/site", _Resp(200, {"default_branch": "main"})),
    ]))


def test_inspect_says_what_a_static_front_end_will_do_when_buildpacks_are_on(monkeypatch):
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")
    _vite_repo(monkeypatch, '{"scripts": {"build": "vite build"}, "devDependencies": {"vite": "5"}}')
    preflight = inspect_repository(TOKEN, "https://github.com/acme/site")["preflight"]
    assert preflight["kind"] == "node_static" and preflight["deployable"] is True
    assert "nginx" in preflight["summary"] and "dist/" in preflight["summary"]


def test_inspect_gives_the_fix_for_a_node_project_that_cannot_run(monkeypatch):
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")
    _vite_repo(monkeypatch, '{"dependencies": {"express": "4"}}')
    preflight = inspect_repository(TOKEN, "https://github.com/acme/site")["preflight"]
    assert preflight["deployable"] is False and '"start" script' in preflight["fix"]


def test_inspect_points_at_the_subfolder_that_holds_the_project(monkeypatch):
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")
    package = '{"scripts": {"build": "vite build"}, "devDependencies": {"vite": "5"}}'
    _use(monkeypatch, _Client([
        ("/repos/acme/site/git/trees/main", _Resp(200, {"tree": [
            {"path": "README.md", "type": "blob"}, {"path": "web/package.json", "type": "blob"},
        ]})),
        ("/repos/acme/site/contents/web/package.json", _Resp(200, {"content": base64.b64encode(package.encode()).decode()})),
        ("/repos/acme/site", _Resp(200, {"default_branch": "main"})),
    ]))
    preflight = inspect_repository(TOKEN, "https://github.com/acme/site")["preflight"]
    assert preflight["deployable"] is True and preflight["build_context"] == "web"
    assert preflight["label"] == "Static site (Vite) in web/" and preflight["port"] == 8080


def test_inspect_reports_no_preflight_with_buildpacks_off(monkeypatch):
    monkeypatch.delenv("BUILDPACKS_ENABLED", raising=False)
    _vite_repo(monkeypatch, "{}")
    assert inspect_repository(TOKEN, "https://github.com/acme/site")["preflight"] is None


def test_inspect_unknown_repo_and_branch(monkeypatch):
    _use(monkeypatch, _Client([("/repos/acme/missing", _Resp(404, {}))]))
    with pytest.raises(GithubLookupError) as e:
        inspect_repository(TOKEN, "https://github.com/acme/missing")
    assert e.value.code == "repo_not_found" and e.value.status == 404
    _use(monkeypatch, _Client([
        ("/repos/acme/widgets/git/trees/nope", _Resp(404, {})),
        ("/repos/acme/widgets", _Resp(200, {"default_branch": "main"})),
    ]))
    with pytest.raises(GithubLookupError) as e:
        inspect_repository(TOKEN, "https://github.com/acme/widgets", "nope")
    assert e.value.code == "branch_not_found"


def test_inspect_in_dev_mode_is_deterministic(dev_mode):
    info = inspect_repository(None, "https://github.com/aklamaash/orders-api")
    assert info["dockerfile_path"] == "services/api/Dockerfile" and info["port"] == 8000
    assert inspect_repository(None, "https://github.com/aklamaash/anything")["port"] == 8080
    assert inspect_repository(None, "https://github.com/aklamaash/storefront")["env_keys"] == ["DATABASE_URL", "SESSION_SECRET"]


@pytest.mark.parametrize("text,port", [
    ("FROM x\nEXPOSE 8080\n", 8080),
    ("FROM x\n  expose 3000/tcp\n", 3000),
    ("FROM x\nEXPOSE 70000\n", None),
    ("FROM x\n", None),
    ("# EXPOSE 9\nEXPOSE 9090 9091\n", 9090),
])
def test_parse_exposed_port(text, port):
    assert parse_exposed_port(text) == port


# ── views ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def user_row(schema_db):
    from django.conf import settings
    from shared.crypto.github_token import seal

    from api.models.user import User

    return User.objects.create(
        id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u",
        metadata={"github": {"username": "aklamaash", "token": seal(TOKEN, settings.GITHUB_TOKEN_ENCRYPTION_KEYS)}},
    )


@pytest.mark.django_db
def test_repositories_view_uses_the_stored_token(monkeypatch, user_row):
    client = _use(monkeypatch, _Client([("/user/repos", _Resp(200, [
        {"full_name": "aklamaash/app", "html_url": "https://github.com/aklamaash/app", "default_branch": "main", "private": False},
    ]))]))
    request = APIRequestFactory().get("/api/v1/applications/github/repos/", {"q": "app"})
    force_authenticate(request, user=SimpleNamespace(id=user_row.id))
    response = github_repositories(request)
    assert response.status_code == 200
    assert response.data["repositories"][0]["full_name"] == "aklamaash/app"
    assert client.calls[0][1]["headers"]["Authorization"] == f"token {TOKEN}"


@pytest.mark.django_db
def test_repositories_view_without_a_github_token_is_409(schema_db):
    from api.models.user import User

    u = User.objects.create(id=uuid.uuid4(), email=f"n-{uuid.uuid4()}@e.io", user_name="n")
    request = APIRequestFactory().get("/api/v1/applications/github/repos/")
    force_authenticate(request, user=SimpleNamespace(id=u.id))
    response = github_repositories(request)
    assert response.status_code == 409 and response.data["code"] == "github_not_connected"


@pytest.mark.django_db
def test_repository_info_view_validates_url_and_returns_inspection(monkeypatch, user_row):
    _use(monkeypatch, _Client([
        ("/repos/aklamaash/app/git/trees/main", _Resp(200, {"tree": [{"path": "Dockerfile", "type": "blob"}]})),
        ("/repos/aklamaash/app/contents/Dockerfile", _Resp(200, {"content": _dockerfile(8080)})),
        ("/repos/aklamaash/app", _Resp(200, {"default_branch": "main"})),
    ]))
    factory = APIRequestFactory()
    bad = factory.get("/api/v1/applications/github/repo-info/", {"url": "not a repo"})
    force_authenticate(bad, user=SimpleNamespace(id=user_row.id))
    assert github_repository_info(bad).status_code == 400
    missing = factory.get("/api/v1/applications/github/repo-info/")
    force_authenticate(missing, user=SimpleNamespace(id=user_row.id))
    assert github_repository_info(missing).status_code == 400
    ok = factory.get("/api/v1/applications/github/repo-info/", {"url": "https://github.com/aklamaash/app"})
    force_authenticate(ok, user=SimpleNamespace(id=user_row.id))
    response = github_repository_info(ok)
    assert response.status_code == 200
    assert response.data["dockerfile_path"] == "Dockerfile" and response.data["port"] == 8080
