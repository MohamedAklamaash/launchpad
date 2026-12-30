"""Source connections made by signing in with GitLab or Bitbucket: stored from the auth service's registered
event, refreshed on use, and marked 'needs reconnect' when the provider refuses the refresh token."""
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.conf import settings as django_settings
from django.utils import timezone

from api.tests.source_fakes import GITLAB_TOKEN, FakeGitLab
from api.tests.test_source_providers import call

HOSTS_ENV = "CLOUD_API_ENDPOINT_URL_SOURCE_TEST_HOSTS"
BASE = "https://gitlab.example"


@pytest.fixture(autouse=True)
def prod_mode_with_flag(monkeypatch, settings):
    from api.sources import lookup

    settings.SOURCE_PROVIDERS_ENABLED = True
    settings.AUTH_SERVICE_URL = "http://auth.internal"
    monkeypatch.setattr(lookup, "app_config", SimpleNamespace(mode="prod"))


@pytest.fixture
def user(schema_db):
    from api.models.user import User

    return User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")


def sealed(provider, value):
    from shared.crypto.github_token import seal

    from api.sources.credentials import _aad

    return seal(value, django_settings.GITHUB_TOKEN_ENCRYPTION_KEYS, aad=_aad(provider))


def event_connection(provider="gitlab", base_url=BASE, access="at-1", refresh="rt-1", expires_in=7200):
    return {
        "provider": provider, "base_url": base_url, "account_label": "alex",
        "sealed_token": sealed(provider, access),
        "sealed_refresh_token": sealed(provider, refresh) if refresh else None,
        "expires_at": (timezone.now() + timedelta(seconds=expires_in)).isoformat(), "scope": "api",
    }


def stored(user, **kwargs):
    from api.messaging.consumers.user import store_source_connections
    from api.sources import credentials

    store_source_connections(user, [event_connection(**kwargs)])
    return credentials.find(user, kwargs.get("provider", "gitlab"), kwargs.get("base_url", BASE))


def auth_replies(status, body=None):
    return patch("api.sources.credentials.requests.post",
                 return_value=MagicMock(status_code=status, json=lambda: body or {}))


@pytest.mark.django_db
def test_a_node_sealed_token_opens_here_and_only_for_its_own_provider():
    from shared.crypto.github_token import GithubTokenCryptoError, load_keys, open_token

    keys = load_keys("BwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwcHBwc=", False)
    vector = "enc:v1:4bb06f8e:AwMDAwMDAwMDAwMDRIqOYChHLTFXLCIyjCKea4jdnCVJtKJF9zMzrqeEz3yO"

    assert open_token(vector, keys, aad=b"launchpad:source-token:v1:gitlab")[0] == "at-cross-language"
    with pytest.raises(GithubTokenCryptoError):
        open_token(vector, keys, aad=b"launchpad:source-token:v1:bitbucket")


@pytest.mark.django_db
def test_the_registered_event_creates_the_connection_with_no_token_in_the_listing(user):
    from api.views.source_providers import source_connections

    row = stored(user)

    assert (row.token_kind, row.status, row.account_label) == ("oauth", "active", "alex")
    assert row.sealed_refresh_token and "at-1" not in row.sealed_token
    [listed] = call(source_connections, user).data["connections"]
    assert (listed["provider"], listed["auth"], listed["status"]) == ("gitlab", "oauth", "active")
    assert "at-1" not in str(listed) and "rt-1" not in str(listed)


@pytest.mark.django_db
def test_a_token_sealed_for_another_provider_is_not_stored(user):
    from api.messaging.consumers.user import store_source_connections
    from api.models.source_credential import SourceCredential

    forged = event_connection(provider="gitlab")
    forged["sealed_token"] = sealed("bitbucket", "at-1")
    store_source_connections(user, [forged, "garbage", {"provider": "gitlab"}])

    assert SourceCredential.objects.count() == 0


@pytest.mark.django_db
def test_a_fresh_token_is_used_as_is_without_calling_the_auth_service(user):
    from api.sources import credentials

    row = stored(user)
    with auth_replies(200) as post:
        assert credentials.open_secret(row) == "at-1"
    post.assert_not_called()


@pytest.mark.django_db
def test_an_expiring_token_is_refreshed_on_use_and_the_new_pair_is_stored(user):
    from api.sources import credentials

    row = stored(user, expires_in=30)
    body = {"access_token": "at-2", "refresh_token": "rt-2",
            "expires_at": (timezone.now() + timedelta(hours=2)).isoformat()}
    with auth_replies(200, body) as post:
        assert credentials.open_secret(row) == "at-2"
        assert credentials.open_secret(credentials.find(user, "gitlab", BASE)) == "at-2"
    assert post.call_count == 1
    assert post.call_args.kwargs["json"] == {"refresh_token": "rt-1"}
    assert post.call_args.kwargs["headers"]["X-INTERNAL-TOKEN"] == django_settings.INTERNAL_AUTH_TOKEN
    assert post.call_args.args[0] == "http://auth.internal/api/v1/user/oauth/gitlab/refresh"
    fresh = credentials.find(user, "gitlab", BASE)
    assert fresh.status == "active" and fresh.expires_at > timezone.now() + timedelta(hours=1)


@pytest.mark.django_db
def test_a_refused_refresh_token_marks_the_connection_needs_reconnect_and_stops_calling(user):
    from api.sources import credentials
    from api.views.source_providers import source_connections, source_repositories

    row = stored(user, expires_in=30)
    with auth_replies(400, {"code": "refresh_rejected"}) as post:
        assert credentials.open_secret(row) is None
        assert credentials.open_secret(credentials.find(user, "gitlab", BASE)) is None
    assert post.call_count == 1
    assert credentials.find(user, "gitlab", BASE).status == "needs_reconnect"
    [listed] = call(source_connections, user).data["connections"]
    assert listed["status"] == "needs_reconnect"
    response = call(source_repositories, user, provider="gitlab")
    assert response.status_code == 409 and response.data["code"] == "source_not_connected"


@pytest.mark.django_db
def test_an_unreachable_auth_service_keeps_a_still_valid_token_and_does_not_flag_the_connection(user):
    from api.sources import credentials

    row = stored(user, expires_in=60)
    with patch("api.sources.credentials.requests.post", side_effect=requests.ConnectionError()):
        assert credentials.open_secret(row) == "at-1"
    assert credentials.find(user, "gitlab", BASE).status == "active"

    expired = stored(user, base_url="https://other.example", expires_in=-5)
    with auth_replies(503):
        assert credentials.open_secret(expired) is None
    assert credentials.find(user, "gitlab", "https://other.example").status == "active"


@pytest.mark.django_db
def test_signing_in_again_repairs_a_needs_reconnect_connection(user):
    from api.sources import credentials

    row = stored(user, expires_in=30)
    with auth_replies(400):
        credentials.open_secret(row)
    assert credentials.find(user, "gitlab", BASE).status == "needs_reconnect"

    again = stored(user, access="at-9", refresh="rt-9")

    assert again.status == "active" and credentials.open_secret(again) == "at-9"


@pytest.mark.django_db
def test_a_pasted_token_never_refreshes_and_pasting_replaces_a_sign_in_connection(user, monkeypatch):
    from api.sources import credentials

    monkeypatch.setenv(HOSTS_ENV, "1")
    stored(user, expires_in=-5)
    pasted = credentials.save(user, "gitlab", BASE, "glpat-" + "x" * 20, "me")

    assert (pasted.token_kind, pasted.sealed_refresh_token, pasted.expires_at) == ("pasted", "", None)
    with auth_replies(200) as post:
        assert credentials.open_secret(pasted).startswith("glpat-")
    post.assert_not_called()


@pytest.mark.django_db
def test_a_sign_in_token_lists_repositories_through_the_gitlab_adapter(user, monkeypatch):
    from api.messaging.consumers.user import store_source_connections
    from api.sources import credentials
    from api.views.source_providers import source_repositories

    monkeypatch.setenv(HOSTS_ENV, "1")
    server = FakeGitLab()
    try:
        store_source_connections(user, [event_connection(base_url=server.base, access=GITLAB_TOKEN)])
        response = call(source_repositories, user, provider="gitlab")
    finally:
        server.stop()

    assert response.status_code == 200
    assert response.data["repositories"][0]["full_name"] == "acme/shop"
    assert credentials.find(user, "gitlab", server.base).token_kind == "oauth"
