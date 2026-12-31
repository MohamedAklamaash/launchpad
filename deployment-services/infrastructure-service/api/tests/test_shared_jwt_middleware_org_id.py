import json

import jwt
from django.test import RequestFactory
from django.test.utils import override_settings
from shared.middleware.authentication import JWTAuthMiddleware
from shared.utils.org_id import personal_org_id

SECRET = "x" * 40
LEGACY_USER_ID = "019f2c2b-9b19-71a9-8f3e-cd81d13effb9"


def _middleware():
    captured = {}

    def _get_response(request):
        captured["user"] = request.user
        return "downstream-called"

    middleware = JWTAuthMiddleware(get_response=_get_response)
    return middleware, captured


def _authed_request(token):
    request = RequestFactory().get("/api/v1/infrastructures/")
    request.headers = {"Authorization": f"Bearer {token}"}
    return request


@override_settings(JWT_SECRET=SECRET, ORGS_ENABLED=False)
def test_flag_off_never_sets_org_id_even_for_a_token_with_no_claim():
    token = jwt.encode({"sub": LEGACY_USER_ID}, SECRET, algorithm="HS256")
    middleware, captured = _middleware()
    response = middleware(_authed_request(token))

    assert response == "downstream-called"
    assert not hasattr(captured["user"], "org_id")


@override_settings(JWT_SECRET=SECRET, ORGS_ENABLED=True)
def test_flag_on_token_with_no_org_id_claim_resolves_to_the_personal_org():
    token = jwt.encode({"sub": LEGACY_USER_ID}, SECRET, algorithm="HS256")
    middleware, captured = _middleware()
    response = middleware(_authed_request(token))

    assert response == "downstream-called"
    expected = str(personal_org_id(LEGACY_USER_ID))
    assert captured["user"].org_id == expected
    assert captured["user"].get("org_id") == expected
    assert captured["user"].to_dict()["org_id"] == expected


@override_settings(JWT_SECRET=SECRET, ORGS_ENABLED=True)
def test_flag_on_token_with_an_org_id_claim_keeps_the_claimed_value_unchanged():
    switched_org_id = "11111111-1111-1111-1111-111111111111"
    token = jwt.encode({"sub": LEGACY_USER_ID, "org_id": switched_org_id}, SECRET, algorithm="HS256")
    middleware, captured = _middleware()
    response = middleware(_authed_request(token))

    assert response == "downstream-called"
    assert captured["user"].org_id == switched_org_id


@override_settings(JWT_SECRET=SECRET, ORGS_ENABLED=True)
def test_flag_on_a_differently_cased_org_id_claim_is_canonicalized():
    switched_org_id = "11111111-1111-1111-1111-111111111111"
    token = jwt.encode(
        {"sub": LEGACY_USER_ID, "org_id": switched_org_id.upper()}, SECRET, algorithm="HS256",
    )
    middleware, captured = _middleware()
    middleware(_authed_request(token))

    assert captured["user"].org_id == switched_org_id
    assert captured["user"].get("org_id") == switched_org_id


@override_settings(JWT_SECRET=SECRET, ORGS_ENABLED=True)
def test_flag_on_a_non_uuid_sub_is_rejected_401_not_500():
    token = jwt.encode({"sub": "not-a-uuid-legacy-id"}, SECRET, algorithm="HS256")
    middleware, _captured = _middleware()
    response = middleware(_authed_request(token))

    assert response.status_code == 401
    assert json.loads(response.content) == {
        "message": "Invalid organization scope", "details": None,
    }


@override_settings(JWT_SECRET=SECRET, ORGS_ENABLED=True)
def test_flag_on_a_malformed_org_id_claim_is_rejected_401_not_silently_accepted():
    token = jwt.encode({"sub": LEGACY_USER_ID, "org_id": "not-a-uuid"}, SECRET, algorithm="HS256")
    middleware, _captured = _middleware()
    response = middleware(_authed_request(token))

    assert response.status_code == 401
    assert json.loads(response.content) == {
        "message": "Invalid organization scope", "details": None,
    }


@override_settings(JWT_SECRET=SECRET, ORGS_ENABLED=True)
def test_flag_on_account_id_claim_passes_through_unmodified():
    token = jwt.encode(
        {"sub": LEGACY_USER_ID, "account_id": "9762168d-fbdc-5ee1-aa27-39ad30b6223f"},
        SECRET,
        algorithm="HS256",
    )
    middleware, captured = _middleware()
    middleware(_authed_request(token))

    assert captured["user"].account_id == "9762168d-fbdc-5ee1-aa27-39ad30b6223f"
