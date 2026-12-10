from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from rest_framework.test import APIRequestFactory


def _success(query):
    from api.views.payment import payment_success

    return payment_success(APIRequestFactory().get("/api/v1/payments/success/", query))


@patch("api.views.payment.payment_service.verify_session")
def test_success_redirect_encodes_the_session_id(verify):
    response = _success({"session_id": "cs_1&next=https://evil.example/#x"})
    target = urlsplit(response["Location"])
    assert target.path == "/payment/success"
    assert parse_qs(target.query) == {"session_id": ["cs_1&next=https://evil.example/#x"]}
    assert target.fragment == ""
    verify.assert_called_once_with("cs_1&next=https://evil.example/#x")


@patch("api.views.payment.payment_service.verify_session")
def test_success_redirect_without_a_session_id_has_no_query(verify):
    response = _success({})
    assert urlsplit(response["Location"]).query == ""
    verify.assert_not_called()


@patch("api.views.payment.payment_service.verify_session", side_effect=RuntimeError("boom"))
def test_verification_failure_still_redirects_to_our_frontend(_verify):
    from api.common.env.application import app_config

    response = _success({"session_id": "cs_1"})
    assert response.status_code == 302
    assert response["Location"].startswith(f"{app_config.frontend_url}/payment/success?")
