"""GitHub OAuth token sealing (shared/crypto/github_token.py) and its one reader,
aws/github_source.get_github_token_for_application."""
import base64
import logging
import os
import uuid

import pytest
from aws.github_source import get_github_token_for_application
from shared.crypto.github_token import (
    DEV_FALLBACK_KEY,
    GithubTokenCryptoError,
    load_keys,
    open_token,
    seal,
)

TOKEN = "gho_secret_value_never_leaks"

# Same vector as identity-services/services/auth-service/src/utils/github-token-crypto.test.ts.
VECTOR_KEY = base64.b64encode(bytes(range(32))).decode()
VECTOR_SEALED = "enc:v1:630dcd29:AAECAwQFBgcICQoLIGq5RLOAoW_iM8j_3oIdA9zntQfETmlLAF7VDs3F6XfHbbyoXGQhwEYFyA"


def _key():
    return base64.b64encode(os.urandom(32)).decode()


def test_shared_cross_language_vector():
    keys = load_keys(VECTOR_KEY, is_dev=False)
    assert seal("gho_vector_token_1234567890", keys, nonce=bytes(range(12))) == VECTOR_SEALED
    assert open_token(VECTOR_SEALED, keys) == ("gho_vector_token_1234567890", False)


def test_round_trip_uses_a_fresh_nonce_and_hides_the_token():
    keys = load_keys(_key(), is_dev=False)
    a, b = seal(TOKEN, keys), seal(TOKEN, keys)
    assert a != b and TOKEN not in a
    assert a.startswith(f"enc:v1:{keys[0].id}:")
    assert open_token(a, keys) == (TOKEN, False)


def test_tampering_is_rejected():
    keys = load_keys(_key(), is_dev=False)
    sealed = seal(TOKEN, keys)
    head, payload = sealed.rsplit(":", 1)
    for i in range(0, len(payload) - 1, 5):
        flipped = "B" if payload[i] == "A" else "A"
        with pytest.raises(GithubTokenCryptoError):
            open_token(f"{head}:{payload[:i]}{flipped}{payload[i + 1:]}", keys)
    for bad in (sealed[:-6], "enc:v2:abc:def", "enc:v1:nokid", f"enc:v1:00000000:{payload}"):
        with pytest.raises(GithubTokenCryptoError):
            open_token(bad, keys)


def test_legacy_plaintext_is_readable_and_flagged():
    assert open_token(TOKEN, load_keys(_key(), is_dev=False)) == (TOKEN, True)


def test_rotation_old_key_still_decrypts_and_is_flagged():
    old = _key()
    sealed_old = seal(TOKEN, load_keys(old, is_dev=False))
    rotated = load_keys(f"{_key()},{old}", is_dev=False)
    assert open_token(sealed_old, rotated) == (TOKEN, True)


def test_key_policy():
    with pytest.raises(GithubTokenCryptoError):
        load_keys("", is_dev=False)
    assert load_keys("", is_dev=True)[0].key == DEV_FALLBACK_KEY
    assert load_keys("", is_dev=True)[0].id == "ebcfc52f"  # same dev key as auth-service
    with pytest.raises(GithubTokenCryptoError):
        load_keys(base64.b64encode(DEV_FALLBACK_KEY).decode(), is_dev=False)
    for bad in ("CHANGE_ME", base64.b64encode(os.urandom(16)).decode()):
        with pytest.raises(GithubTokenCryptoError):
            load_keys(bad, is_dev=False)
    assert len(load_keys(base64.urlsafe_b64encode(os.urandom(32)).decode(), is_dev=False)) == 1


@pytest.fixture
def make_app(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(stored_token):
        u = User.objects.create(
            id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u",
            metadata={"github": {"token": stored_token, "username": "octocat"}},
        )
        infra = Infrastructure.objects.create(
            user=u, name="i", cloud_provider="aws", max_cpu=1, max_memory=1, code="123456789012",
        )
        return Application.objects.create(
            name="a", user=u, infrastructure=infra,
            project_remote_url="https://github.com/acme/widgets", project_branch="main",
            project_commit_hash="",
        )

    return _make


def _stored(app):
    app.user.refresh_from_db()
    return app.user.metadata["github"]["token"]


def test_reader_opens_a_sealed_token_without_rewriting_it(make_app, settings):
    sealed = seal(TOKEN, settings.GITHUB_TOKEN_ENCRYPTION_KEYS)
    app = make_app(sealed)
    assert get_github_token_for_application(app) == TOKEN
    assert _stored(app) == sealed


def test_reader_reseals_legacy_plaintext(make_app, settings):
    app = make_app(TOKEN)
    assert get_github_token_for_application(app) == TOKEN
    stored = _stored(app)
    assert stored.startswith("enc:v1:") and TOKEN not in stored
    assert app.user.metadata["github"]["username"] == "octocat"
    assert open_token(stored, settings.GITHUB_TOKEN_ENCRYPTION_KEYS) == (TOKEN, False)


def test_reader_reseals_a_value_under_an_older_key(make_app, settings):
    old = load_keys(_key(), is_dev=False)
    app = make_app(seal(TOKEN, old))
    settings.GITHUB_TOKEN_ENCRYPTION_KEYS = settings.GITHUB_TOKEN_ENCRYPTION_KEYS + old
    assert get_github_token_for_application(app) == TOKEN
    assert _stored(app).startswith(f"enc:v1:{settings.GITHUB_TOKEN_ENCRYPTION_KEYS[0].id}:")


def test_reader_never_forwards_ciphertext_it_cannot_open_and_logs_nothing_secret(make_app, caplog):
    foreign = seal(TOKEN, load_keys(_key(), is_dev=False))
    app = make_app(foreign)
    with caplog.at_level(logging.DEBUG):
        assert get_github_token_for_application(app) is None
    assert _stored(app) == foreign
    text = caplog.text + "".join(str(r.__dict__) for r in caplog.records)
    assert TOKEN not in text and foreign.rsplit(":", 1)[1] not in text


def test_full_rotation_through_the_reader_keeps_tokens_readable_until_the_old_key_is_dropped(make_app, settings):
    old_keys = load_keys(_key(), is_dev=False)
    new_keys = load_keys(_key(), is_dev=False)
    read_during_rotation = make_app(seal(TOKEN, old_keys))
    never_read = make_app(seal(TOKEN, old_keys))

    settings.GITHUB_TOKEN_ENCRYPTION_KEYS = old_keys
    assert get_github_token_for_application(read_during_rotation) == TOKEN

    settings.GITHUB_TOKEN_ENCRYPTION_KEYS = new_keys + old_keys
    assert get_github_token_for_application(read_during_rotation) == TOKEN
    assert _stored(read_during_rotation).startswith(f"enc:v1:{new_keys[0].id}:")

    settings.GITHUB_TOKEN_ENCRYPTION_KEYS = new_keys
    assert get_github_token_for_application(read_during_rotation) == TOKEN
    assert get_github_token_for_application(never_read) is None
    assert _stored(never_read).startswith(f"enc:v1:{old_keys[0].id}:")


def test_a_value_under_a_removed_key_fails_closed():
    removed = load_keys(_key(), is_dev=False)
    current = load_keys(_key(), is_dev=False)
    with pytest.raises(GithubTokenCryptoError, match="no configured key"):
        open_token(seal(TOKEN, removed), current)


def test_a_reseal_write_failure_still_returns_the_token_and_leaves_the_row_readable(make_app, settings, monkeypatch, caplog):
    from api.models.user import User

    old = load_keys(_key(), is_dev=False)
    sealed = seal(TOKEN, old)
    app = make_app(sealed)
    settings.GITHUB_TOKEN_ENCRYPTION_KEYS = settings.GITHUB_TOKEN_ENCRYPTION_KEYS + old

    def broken_save(self, *args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(User, "save", broken_save)
    with caplog.at_level(logging.WARNING):
        assert get_github_token_for_application(app) == TOKEN
    monkeypatch.undo()
    assert User.objects.get(id=app.user.id).metadata["github"]["token"] == sealed
    assert TOKEN not in caplog.text
