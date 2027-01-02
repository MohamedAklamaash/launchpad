import jwt
import pytest

from api.common.utils.jwt import ScopedTokenRejected, decode_jwt

SECRET = "x" * 40


def _token(**extra_claims):
    payload = {"sub": "user-1", "email": "user@example.com", "user_name": "user-1", "role": "user"}
    payload.update(extra_claims)
    return jwt.encode(payload, SECRET, algorithm="HS256")


def test_a_normal_session_token_decodes():
    user = decode_jwt(_token(), SECRET)
    assert user.id == "user-1"


def test_a_scoped_token_is_rejected():
    token = _token(scope="password_reset")
    with pytest.raises(ScopedTokenRejected):
        decode_jwt(token, SECRET)


def test_scoped_token_rejected_is_an_invalid_token_error():
    assert issubclass(ScopedTokenRejected, jwt.InvalidTokenError)


def test_an_empty_scope_string_is_not_treated_as_scoped():
    user = decode_jwt(_token(scope=""), SECRET)
    assert user.id == "user-1"
