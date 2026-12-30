# ruff: noqa: F811
"""Fix pull requests end to end through the views, for GitHub, GitLab and Bitbucket, against fake servers
with an in-memory git behind them (api/tests/change_fakes.py). Nothing here talks to a real provider."""
import json
import logging
import uuid
from types import SimpleNamespace

import pytest
from aws import github_source
from django.conf import settings as django_settings
from rest_framework.test import APIRequestFactory, force_authenticate
from shared.auth.api_token import required_scope
from shared.crypto.github_token import seal
from shared.ratelimit import quota as quota_mod

from api.tests.change_fakes import (
    EXEC,
    GITHUB_TOKEN,
    PLAIN,
    FakeBitbucketRepo,
    FakeGitHub,
    FakeGitLabRepo,
)
from api.tests.source_fakes import BITBUCKET_TOKEN, GITLAB_TOKEN
from api.tests.test_deploy_quota import FakeRedis
from api.tests.test_source_providers import (  # noqa: F401  (fixtures)
    call,
    connect,
    make_app,
    prod_mode_with_flag,
    test_hosts,
    user,
)

PACKAGE = json.dumps({"name": "shop", "main": "server.js", "dependencies": {"express": "^4.19.0"}}, indent=2) + "\n"
NODE_REPO = {"package.json": PACKAGE, "server.js": "require('express')()\n"}
BRANCH = "launchpad/fix-node-start-script"
TOKENS = (GITHUB_TOKEN, GITLAB_TOKEN, BITBUCKET_TOKEN)


@pytest.fixture(autouse=True)
def feature_on(settings, monkeypatch):
    settings.FIX_PULL_REQUESTS_ENABLED = True
    settings.FIX_PULL_REQUESTS_PER_USER_PER_HOUR = 10
    redis = FakeRedis()
    monkeypatch.setattr(quota_mod, "_redis", lambda: redis)


class Forge:
    def __init__(self, provider, server, user, url):
        self.provider, self.server, self.user, self.url = provider, server, user, url
        self.fix_dir = f"/api/v1/applications/{uuid.uuid4()}/fix-proposals/"

    def app(self, **extra):
        return make_app(self.user, self.provider, self.url, **extra)


@pytest.fixture(params=["github", "gitlab", "bitbucket"])
def forge_for(request, user, test_hosts, monkeypatch):
    servers = []

    def make(files=None, modes=None, provider=None) -> Forge:
        provider = provider or request.param
        if provider == "github":
            server = FakeGitHub(files, modes)
            monkeypatch.setattr(github_source, "GITHUB_API_BASE", server.base)
            user.metadata = {"github": {"username": "alice", "token": seal(GITHUB_TOKEN, django_settings.GITHUB_TOKEN_ENCRYPTION_KEYS)}}
            user.save()
            url = "https://github.com/acme/shop"
        elif provider == "gitlab":
            server = FakeGitLabRepo(files, modes)
            assert connect(user, "gitlab", GITLAB_TOKEN, base_url=server.base).status_code == 200
            url = f"{server.base}/acme/shop"
        else:
            server = FakeBitbucketRepo(files, modes)
            monkeypatch.setenv("CLOUD_API_ENDPOINT_URL_BITBUCKET_API", server.api_base)
            monkeypatch.setenv("CLOUD_API_ENDPOINT_URL_BITBUCKET_WEB", server.base)
            assert connect(user, "bitbucket", BITBUCKET_TOKEN).status_code == 200
            url = f"{server.base}/acme/shop"
        servers.append(server)
        return Forge(provider, server, user, url)

    yield make
    for server in servers:
        server.stop()


def list_fixes(forge, app, actor=None):
    from api.views.fix_proposals import application_fix_proposals

    return call(application_fix_proposals, actor or forge.user, app_id=app.id)


def open_pr(forge, app, fix_id="node-start-script", actor=None):
    from api.views.fix_proposals import application_fix_pull_request

    return call(application_fix_pull_request, actor or forge.user, "post", data={}, app_id=app.id, fix_id=fix_id)


def fix_ids(response):
    return [p["id"] for p in response.data["proposals"]]


@pytest.mark.django_db
def test_the_dialog_gets_the_fix_with_a_numbered_diff_and_who_will_commit(forge_for):
    forge = forge_for(NODE_REPO)
    response = list_fixes(forge, forge.app())

    assert response.status_code == 200, response.data
    assert response.data["access"] == {"can_write": True, "identity": "alice", "reason": "", "message": "", "reconnect": ""}
    assert (response.data["repository"], response.data["branch"], response.data["redeploy"]) == ("acme/shop", "main", "auto_deploy")
    [fix] = [p for p in response.data["proposals"] if p["id"] == "node-start-script"]
    [file] = fix["files"]
    assert (file["path"], file["status"], file["mode"]) == ("package.json", "modified", PLAIN)
    added = [line for line in file["lines"] if line["type"] == "add"]
    assert any('"start": "node server.js"' in line["text"] for line in added) and all(line["new_no"] for line in added)
    assert not forge.server.written()


@pytest.mark.django_db
def test_opening_the_pull_request_commits_to_a_new_branch_and_leaves_the_default_branch_alone(forge_for):
    forge = forge_for(NODE_REPO)
    app = forge.app()
    before = forge.server.head

    response = open_pr(forge, app)

    assert response.status_code == 201, response.data
    assert forge.server.head == before and forge.server.branches[BRANCH] != before
    branch_files = forge.server.files_at(BRANCH)
    assert json.loads(branch_files["package.json"][1])["scripts"] == {"start": "node server.js"}
    assert branch_files["server.js"] == forge.server.files_at("main")["server.js"]
    [pr] = forge.server.prs
    assert "Launchpad" in json.dumps(pr) and "package.json" in json.dumps(pr)
    assert response.data["pull_request"]["url"].endswith("1") and response.data["pull_request"]["created"] is True
    assert response.data["branch"] == BRANCH
    sent = b"".join(r["body"] for r in forge.server.requests if r["method"] != "GET").decode()
    assert '"force": true' not in sent and "committer" not in sent and '"author"' not in sent and "author=" not in sent
    assert not any(token in json.dumps(response.data) for token in TOKENS)


@pytest.mark.django_db
def test_asking_twice_returns_the_open_pull_request_without_new_writes(forge_for):
    forge = forge_for(NODE_REPO)
    app = forge.app()
    first = open_pr(forge, app)
    writes = len([r for r in forge.server.requests if r["method"] != "GET"])

    again = open_pr(forge, app)

    assert again.status_code == 200 and again.data["pull_request"]["created"] is False
    assert again.data["pull_request"]["url"] == first.data["pull_request"]["url"]
    assert len(forge.server.prs) == 1
    assert len([r for r in forge.server.requests if r["method"] != "GET"]) == writes


@pytest.mark.django_db
def test_a_leftover_branch_without_a_pull_request_is_never_overwritten(forge_for):
    forge = forge_for(NODE_REPO)
    forge.server.branches[BRANCH] = forge.server.head
    response = open_pr(forge, forge.app())

    assert response.status_code == 409 and response.data["code"] == "fix_branch_exists"
    assert response.data["failure_hint"]["code"] == "fix_branch_exists"
    assert forge.server.branches[BRANCH] == forge.server.head and not forge.server.prs


@pytest.mark.django_db
def test_the_executable_bit_is_a_mode_only_change_where_the_provider_can_set_it(forge_for):
    files = {"Procfile": "web: ./start.sh\n", "start.sh": "#!/bin/sh\nexec node server.js\n", "package.json": json.dumps({"scripts": {"start": "x"}}, indent=2) + "\n"}
    forge = forge_for(files, {"start.sh": PLAIN})
    app = forge.app()
    listed = list_fixes(forge, app)

    if forge.provider == "bitbucket":
        assert "executable-start-script" not in fix_ids(listed)
        return
    [fix] = [p for p in listed.data["proposals"] if p["id"] == "executable-start-script"]
    assert fix["files"] == [{"path": "start.sh", "status": "mode", "mode": EXEC, "previous_mode": PLAIN, "lines": []}]
    assert open_pr(forge, app, "executable-start-script").status_code == 201
    mode, text = forge.server.files_at("launchpad/fix-executable-start-script")["start.sh"]
    assert (mode, text) == (EXEC, files["start.sh"])
    assert forge.server.files_at("main")["start.sh"][0] == PLAIN


@pytest.mark.django_db
def test_a_monorepo_fix_is_committed_under_the_build_context(forge_for):
    forge = forge_for({f"web/{k}": v for k, v in NODE_REPO.items()})
    app = forge.app(build_context="web")

    [fix] = [p for p in list_fixes(forge, app).data["proposals"] if p["id"] == "node-start-script"]
    assert fix["files"][0]["path"] == "web/package.json"
    assert open_pr(forge, app).status_code == 201
    assert "scripts" in json.loads(forge.server.files_at(BRANCH)["web/package.json"][1])


@pytest.mark.django_db
def test_a_token_that_cannot_write_gets_the_reason_and_a_reconnect_and_nothing_is_written(forge_for):
    forge = forge_for(NODE_REPO)
    if forge.provider == "github":
        forge.server.scopes_header = "read:user"
    elif forge.provider == "gitlab":
        forge.server.token_scopes = ["read_api", "read_repository"]
    else:
        forge.server.scopes_header = "repository"
    app = forge.app()

    listed = list_fixes(forge, app)
    assert listed.data["access"]["can_write"] is False
    assert listed.data["access"]["reason"] == "fix_write_scope_missing"
    assert listed.data["access"]["reconnect"] == ("oauth" if forge.provider == "github" else "token")
    response = open_pr(forge, app)

    assert response.status_code == 403 and response.data["code"] == "fix_write_scope_missing"
    assert response.data["access"]["reconnect"] == listed.data["access"]["reconnect"]
    assert response.data["failure_hint"]["steps"] and not forge.server.written("") and not forge.server.prs


@pytest.mark.django_db
def test_no_push_access_and_an_archived_repository_are_named_before_any_write(forge_for):
    forge = forge_for(NODE_REPO)
    app = forge.app()
    if forge.provider == "bitbucket":
        pytest.skip("Bitbucket exposes no per-repository write flag; a refused write is covered by the next test")
    forge.server.can_push, forge.server.access_level = False, 10
    assert open_pr(forge, app).data["code"] == "fix_no_push_access"
    forge.server.can_push, forge.server.access_level, forge.server.archived = True, 40, True
    assert open_pr(forge, app).data["code"] == "fix_repo_archived"
    assert not forge.server.written("") and not forge.server.prs


@pytest.mark.django_db
@pytest.mark.parametrize("status,code", [(403, "fix_no_push_access"), (422, "fix_push_refused")])
def test_a_refused_branch_creation_maps_to_a_hint_and_leaves_nothing_behind(forge_for, status, code):
    forge = forge_for(NODE_REPO)
    forge.server.reject_branch_status = status
    response = open_pr(forge, forge.app())

    assert response.data["code"] == code and response.data["failure_hint"]["code"] == code
    assert set(forge.server.branches) == {"main"} and not forge.server.prs


@pytest.mark.django_db
def test_a_failed_commit_removes_the_branch_it_just_created(forge_for):
    forge = forge_for(NODE_REPO)
    forge.server.reject_commit_status = 422
    response = open_pr(forge, forge.app())

    assert response.status_code == 409 and response.data["code"] == "fix_push_refused"
    assert set(forge.server.branches) == {"main"} and not forge.server.prs


@pytest.mark.django_db
def test_the_hourly_limit_counts_new_pull_requests_not_repeats(forge_for, settings):
    settings.FIX_PULL_REQUESTS_PER_USER_PER_HOUR = 1
    forge = forge_for({**NODE_REPO, ".nvmrc": "v12\n"})
    app = forge.app()
    assert open_pr(forge, app).status_code == 201

    assert open_pr(forge, app).status_code == 200
    limited = open_pr(forge, app, "node-version-pin")

    assert limited.status_code == 429 and limited.data["code"] == "quota_exceeded"
    assert limited["Retry-After"] and "launchpad/fix-node-version-pin" not in forge.server.branches


@pytest.mark.django_db
def test_an_unreachable_rate_limiter_is_a_503_and_nothing_is_written(forge_for, monkeypatch):
    import redis

    def down():
        raise redis.RedisError("down")

    forge = forge_for(NODE_REPO)
    app = forge.app()
    monkeypatch.setattr(quota_mod, "_redis", down)

    response = open_pr(forge, app)

    assert response.status_code == 503
    assert not forge.server.written("") and not forge.server.prs


@pytest.mark.django_db
def test_the_audit_log_names_user_repository_fix_and_pull_request_but_never_a_token(forge_for, caplog):
    forge = forge_for(NODE_REPO)
    with caplog.at_level(logging.DEBUG):
        response = open_pr(forge, forge.app())

    [record] = [r for r in caplog.records if r.name == "audit.fix_pull_requests"]
    assert (record.user_id, record.repository, record.fix_id) == (str(forge.user.id), "acme/shop", "node-start-script")
    assert record.pull_request_url == response.data["pull_request"]["url"] and record.provider == forge.provider
    everything = caplog.text + json.dumps({k: str(v) for k, v in vars(record).items()})
    assert not any(token in everything for token in TOKENS)


@pytest.mark.django_db
def test_only_someone_who_may_deploy_the_application_can_list_or_open(forge_for):
    from api.models.user import User

    forge = forge_for(NODE_REPO)
    app = forge.app()
    stranger = User.objects.create(id=uuid.uuid4(), email="s@e.io", user_name="s")

    assert list_fixes(forge, app, actor=stranger).status_code == 403
    assert open_pr(forge, app, actor=stranger).status_code == 403
    assert not forge.server.written("") and not forge.server.prs


@pytest.mark.django_db
def test_an_api_token_cannot_open_a_pull_request_and_may_only_list(forge_for):
    from api.views.fix_proposals import application_fix_pull_request

    forge = forge_for(NODE_REPO)
    app = forge.app()
    path = f"/api/v1/applications/{app.id}/fix-proposals/"
    assert required_scope("GET", path) == "read"
    assert required_scope("POST", f"{path}node-start-script/pull-request/") is None

    request = APIRequestFactory().post(f"{path}node-start-script/pull-request/", {}, format="json")
    request.api_token = {"scope": "deploy"}
    force_authenticate(request, user=forge.user)
    response = application_fix_pull_request(request, app_id=app.id, fix_id="node-start-script")
    assert response.status_code == 403 and response.data["code"] == "session_required"
    assert not forge.server.written("") and not forge.server.prs


@pytest.mark.django_db
def test_the_feature_flag_hides_every_route(forge_for, settings):
    forge = forge_for(NODE_REPO)
    settings.FIX_PULL_REQUESTS_ENABLED = False
    app = forge.app()
    forge.server.requests.clear()
    assert list_fixes(forge, app).status_code == 404 and open_pr(forge, app).status_code == 404
    assert not forge.server.requests


@pytest.mark.django_db
def test_a_fix_that_no_longer_applies_or_is_not_a_fix_id_is_refused(forge_for):
    forge = forge_for(NODE_REPO)
    app = forge.app()
    assert open_pr(forge, app, "dockerignore").data["code"] == "fix_not_applicable"
    assert open_pr(forge, app, "Bad_Id").status_code == 404
    assert not forge.server.written("")


@pytest.mark.django_db
def test_a_repository_that_is_not_an_application_yet_gets_the_same_two_calls(forge_for):
    from api.views.fix_proposals import (
        repository_fix_proposals,
        repository_fix_pull_request,
    )

    forge = forge_for(NODE_REPO)
    query = APIRequestFactory().get("/x/", {"url": forge.url, "branch": "main"})
    force_authenticate(query, user=forge.user)
    listed = repository_fix_proposals(query, provider=forge.provider)
    assert listed.status_code == 200 and "node-start-script" in fix_ids(listed) and listed.data["redeploy"] == "after_merge_deploy"

    created = call(repository_fix_pull_request, forge.user, "post", data={"url": forge.url, "branch": "main"},
                   provider=forge.provider, fix_id="node-start-script")
    assert created.status_code == 201 and forge.server.prs


@pytest.mark.django_db
@pytest.mark.parametrize("context", ["../other", "a/../../b", "a//b", "web;rm", "a\\b"])
def test_a_build_context_that_leaves_the_repository_is_refused_before_any_call(forge_for, context):
    from api.views.fix_proposals import repository_fix_proposals

    forge = forge_for(NODE_REPO)
    forge.server.requests.clear()
    query = APIRequestFactory().get("/x/", {"url": forge.url, "build_context": context})
    force_authenticate(query, user=forge.user)

    response = repository_fix_proposals(query, provider=forge.provider)

    assert response.status_code == 400 and response.data["code"] == "invalid_build_context"
    assert not forge.server.requests


@pytest.mark.django_db
def test_a_provider_host_that_resolves_privately_is_never_contacted(forge_for, monkeypatch):
    forge = forge_for(NODE_REPO)
    app = forge.app()
    monkeypatch.delenv("CLOUD_API_ENDPOINT_URL_SOURCE_TEST_HOSTS")
    forge.server.requests.clear()

    response = list_fixes(forge, app)

    assert response.status_code != 200 or response.data["access"]["can_write"] is False
    assert not forge.server.requests


@pytest.mark.django_db
def test_demo_mode_lists_and_opens_a_made_up_pull_request_without_touching_a_provider(user, monkeypatch):
    from api.sources import lookup
    from api.views.fix_proposals import (
        application_fix_proposals,
        application_fix_pull_request,
    )

    monkeypatch.setattr(lookup, "app_config", SimpleNamespace(mode="dev"))
    app = make_app(user, "github", "https://github.com/you/storefront")

    listed = call(application_fix_proposals, user, app_id=app.id)
    assert "node-start-script" in fix_ids(listed) and listed.data["access"]["can_write"]
    first = call(application_fix_pull_request, user, "post", data={}, app_id=app.id, fix_id="node-start-script")
    again = call(application_fix_pull_request, user, "post", data={}, app_id=app.id, fix_id="node-start-script")
    assert first.status_code == 201 and again.status_code == 200
    assert again.data["pull_request"]["url"] == first.data["pull_request"]["url"]
