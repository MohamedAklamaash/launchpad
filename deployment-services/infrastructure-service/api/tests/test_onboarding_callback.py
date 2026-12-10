import sys
import types
import uuid
from unittest.mock import MagicMock, patch

import pytest
from rest_framework.test import APIRequestFactory
from shared.mode import DEMO_INFRASTRUCTURE_MESSAGE


@pytest.fixture(autouse=True)
def _stub_infra_queue():
    """Stub the InfraQueue module the view imports lazily — the real module opens
    Redis connection pools at import time. Installed per-test and restored on
    teardown so it doesn't leak the fake into other test modules in the same run.
    """
    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    sys.modules["api.services.infra_queue"] = fake
    try:
        yield
    finally:
        if previous is not None:
            sys.modules["api.services.infra_queue"] = previous
        else:
            sys.modules.pop("api.services.infra_queue", None)


@pytest.fixture(autouse=True)
def _no_budget(monkeypatch):
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)


@pytest.fixture
def factory():
    return APIRequestFactory()


@pytest.fixture
def view():
    from api.views.infrastructure import infrastructure_onboarding_callback
    return infrastructure_onboarding_callback


@pytest.fixture
def make_user(db):
    from api.models.user import User

    def _make():
        return User.objects.create(
            id=uuid.uuid4(),
            email=f"u-{uuid.uuid4()}@example.com",
            user_name="tester",
        )
    return _make


@pytest.fixture
def make_infra(db, make_user):
    from api.models.infrastructure import Infrastructure

    def _make(*, code="123456789012", cloud_provider="aws", metadata=None):
        return Infrastructure.objects.create(
            user=make_user(),
            name=f"infra-{uuid.uuid4()}",
            cloud_provider=cloud_provider,
            max_cpu=1024,
            max_memory=512,
            code=code,
            metadata=metadata or {},
        )
    return _make


def test_returns_400_when_body_is_empty(factory, view):
    request = factory.post("/api/v1/infrastructures/onboarding/callback/", {}, format="json")
    response = view(request)
    assert response.status_code == 400
    assert "infra_id" in response.data["error"]


def test_returns_400_when_infra_id_is_malformed_uuid(factory, view):
    request = factory.post(
        "/api/v1/infrastructures/onboarding/callback/",
        {"infra_id": "not-a-uuid", "account_id": "123456789012"},
        format="json",
    )
    response = view(request)
    assert response.status_code == 400
    assert "must be a valid UUID" in response.data["error"]


def test_unknown_infra_and_account_mismatch_return_the_same_error(factory, view, make_infra):
    infra = make_infra(code="111111111111")
    token = infra.issue_onboarding_token()

    unknown = view(factory.post(
        "/api/v1/infrastructures/onboarding/callback/",
        {"infra_id": str(uuid.uuid4()), "account_id": "111111111111", "onboarding_token": token},
        format="json",
    ))
    mismatch = view(factory.post(
        "/api/v1/infrastructures/onboarding/callback/",
        {"infra_id": str(infra.id), "account_id": "999999999999", "onboarding_token": token},
        format="json",
    ))

    assert unknown.status_code == mismatch.status_code == 403
    assert unknown.data == mismatch.data


def test_account_mismatch_is_not_revealed_without_a_valid_token(factory, view, make_infra):
    infra = make_infra(code="111111111111")
    infra.issue_onboarding_token()

    response = view(factory.post(
        "/api/v1/infrastructures/onboarding/callback/",
        {"infra_id": str(infra.id), "account_id": "999999999999", "onboarding_token": "wrong"},
        format="json",
    ))

    assert response.status_code == 403
    assert response.data["error"] == "Invalid onboarding token"


def test_token_state_is_not_revealed_without_the_token(factory, view, make_infra):
    from django.utils import timezone

    infra = make_infra(code="123456789012")
    infra.issue_onboarding_token()
    infra.onboarding_token_used_at = timezone.now()
    infra.save(update_fields=["onboarding_token_used_at"])

    response = _post_callback(factory, view, infra, "wrong")

    assert response.data["error"] == "Invalid onboarding token"


def test_returns_400_when_infra_is_not_aws(factory, view, make_infra):
    infra = make_infra(code="123456789012", cloud_provider="azure")
    token = infra.issue_onboarding_token()
    response = _post_callback(factory, view, infra, token)
    assert response.status_code == 400
    assert "Not an AWS infrastructure" in response.data["error"]


def test_attempts_are_throttled_per_infra(factory, view, make_infra, monkeypatch):
    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    seen = {}

    def _over_budget(key, bucket, limit, window):
        seen.update(key=key, bucket=bucket, limit=limit, window=window)
        return 42

    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", _over_budget)
    response = _post_callback(factory, view, infra, token)

    assert response.status_code == 429
    assert response["Retry-After"] == "42"
    assert seen["key"] == str(infra.id)
    assert seen["limit"] <= 10
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None


def test_throttle_fails_closed_when_redis_is_down(factory, view, make_infra, monkeypatch):
    from shared.errors.exception import HttpError

    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()

    def _down(*a, **k):
        raise HttpError(message="Rate limiter unavailable", status_code=503)

    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", _down)
    response = _post_callback(factory, view, infra, token)

    assert response.status_code == 503
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None


def _post_callback(factory, view, infra, token, **overrides):
    payload = {
        "infra_id": str(infra.id),
        "account_id": "123456789012",
        "onboarding_token": token,
    }
    payload.update(overrides)
    request = factory.post(
        "/api/v1/infrastructures/onboarding/callback/", payload, format="json"
    )
    return view(request)


def test_returns_400_when_onboarding_token_missing(factory, view, make_infra):
    infra = make_infra(code="123456789012")
    infra.issue_onboarding_token()
    request = factory.post(
        "/api/v1/infrastructures/onboarding/callback/",
        {"infra_id": str(infra.id), "account_id": "123456789012"},
        format="json",
    )
    response = view(request)
    assert response.status_code == 400
    assert "onboarding_token" in response.data["error"]


def test_returns_403_when_onboarding_token_is_wrong(factory, view, make_infra):
    infra = make_infra(code="123456789012")
    infra.issue_onboarding_token()
    response = _post_callback(factory, view, infra, "not-the-token")
    assert response.status_code == 403
    assert response.data["error"] == "Invalid onboarding token"


def test_returns_403_when_token_already_used(factory, view, make_infra):
    from django.utils import timezone

    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    infra.onboarding_token_used_at = timezone.now()
    infra.save(update_fields=["onboarding_token_used_at"])
    response = _post_callback(factory, view, infra, token)
    assert response.status_code == 403
    assert response.data["error"] == "Onboarding token already used"


def test_returns_403_when_token_expired(factory, view, make_infra):
    from datetime import timedelta

    from django.utils import timezone

    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    infra.onboarding_token_expires_at = timezone.now() - timedelta(minutes=1)
    infra.save(update_fields=["onboarding_token_expires_at"])
    response = _post_callback(factory, view, infra, token)
    assert response.status_code == 403
    assert "expired" in response.data["error"].lower()
    assert "Show setup command" in response.data["error"]


def test_happy_path_returns_202_burns_token_and_enqueues_provision(
    factory, view, make_infra
):
    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    with patch(
        "api.cloud_providers.aws.authenticate.authenticate_infrastructure"
    ) as mock_auth, patch(
        "api.services.infra_queue.InfraQueue"
    ) as mock_queue:
        mock_auth.return_value = None
        response = _post_callback(factory, view, infra, token)
    assert response.status_code == 202
    assert response.data["is_cloud_authenticated"] is True
    assert response.data["infrastructure_id"] == str(infra.id)
    mock_queue.enqueue_provision.assert_called_once_with(str(infra.id))
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is not None


def test_happy_path_records_the_policy_version_the_script_applied(
    factory, view, make_infra
):
    from api.cloud_providers.aws import iam_policy

    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    with patch(
        "api.cloud_providers.aws.authenticate.authenticate_infrastructure"
    ) as mock_auth, patch("api.services.infra_queue.InfraQueue"):
        mock_auth.return_value = None
        response = _post_callback(
            factory, view, infra, token, policy_version=iam_policy.version()
        )
    assert response.status_code == 202
    infra.refresh_from_db()
    assert infra.policy_version == iam_policy.version()
    assert infra.policy_refresh_required() is False


def test_happy_path_still_onboards_when_the_script_reports_no_policy_version(
    factory, view, make_infra
):
    """A script copy pinned before versioning omits the field; onboarding must not break,
    and the infra is left flagged as needing a refresh."""
    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    with patch(
        "api.cloud_providers.aws.authenticate.authenticate_infrastructure"
    ) as mock_auth, patch("api.services.infra_queue.InfraQueue"):
        mock_auth.return_value = None
        response = _post_callback(factory, view, infra, token)
    assert response.status_code == 202
    infra.refresh_from_db()
    assert infra.policy_version is None
    assert infra.policy_refresh_required() is True


def test_returns_403_and_releases_token_when_authenticate_raises_generic_exception(
    factory, view, make_infra
):
    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    with patch(
        "api.cloud_providers.aws.authenticate.authenticate_infrastructure"
    ) as mock_auth, patch(
        "api.views.infrastructure.time.sleep"
    ):
        mock_auth.side_effect = RuntimeError("boom")
        response = _post_callback(factory, view, infra, token)
    assert response.status_code == 403
    assert response.data["error"] == "AssumeRole failed"
    assert response.data["details"] == "RuntimeError"
    assert response.data["retry_after_seconds"] == 30
    # Claim must be released so the customer can re-run the script.
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None


def test_returns_500_and_releases_token_when_enqueue_provision_raises(
    factory, view, make_infra
):
    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    with patch(
        "api.cloud_providers.aws.authenticate.authenticate_infrastructure"
    ) as mock_auth, patch(
        "api.services.infra_queue.InfraQueue"
    ) as mock_queue:
        mock_auth.return_value = None
        mock_queue.enqueue_provision.side_effect = RuntimeError("redis down")
        response = _post_callback(factory, view, infra, token)
    assert response.status_code == 500
    assert response.data["error"] == "Internal error"
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None


def _authenticated_by_seam():
    return patch("api.cloud_providers.aws.authenticate.authenticate_infrastructure", return_value=None)


def _with_mode(monkeypatch, mode):
    from dataclasses import replace

    from api.cloud_providers.aws import authenticate

    monkeypatch.setattr(authenticate, "app_config", replace(authenticate.app_config, mode=mode))


def test_replaying_a_successful_callback_is_refused_and_does_nothing(factory, view, make_infra):
    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    with _authenticated_by_seam() as auth, patch("api.services.infra_queue.InfraQueue") as queue:
        first = _post_callback(factory, view, infra, token)
        replay = _post_callback(factory, view, infra, token)

    assert first.status_code == 202
    assert replay.status_code == 403
    assert replay.data["error"] == "Onboarding token already used"
    assert auth.call_count == 1
    queue.enqueue_provision.assert_called_once_with(str(infra.id))


def test_a_token_for_one_infrastructure_cannot_onboard_another(factory, view, make_infra):
    victim = make_infra(code="123456789012")
    victim.issue_onboarding_token()
    attacker = make_infra(code="123456789012")
    attacker_token = attacker.issue_onboarding_token()

    with _authenticated_by_seam() as auth, patch("api.services.infra_queue.InfraQueue") as queue:
        response = _post_callback(factory, view, victim, attacker_token)

    assert response.status_code == 403
    assert response.data["error"] == "Invalid onboarding token"
    auth.assert_not_called()
    queue.enqueue_provision.assert_not_called()
    for infra in (victim, attacker):
        infra.refresh_from_db()
        assert infra.onboarding_token_used_at is None
        assert infra.is_cloud_authenticated is False


def test_valid_token_for_the_wrong_account_is_refused_without_burning_it(factory, view, make_infra):
    infra = make_infra(code="123456789012")
    token = infra.issue_onboarding_token()
    with _authenticated_by_seam() as auth, patch("api.services.infra_queue.InfraQueue"):
        wrong = _post_callback(factory, view, infra, token, account_id="210987654321")
        right = _post_callback(factory, view, infra, token)

    assert wrong.status_code == 403
    assert right.status_code == 202
    assert auth.call_count == 1


def test_an_infrastructure_with_no_issued_token_cannot_be_onboarded(factory, view, make_infra):
    infra = make_infra(code="123456789012")
    with _authenticated_by_seam() as auth:
        response = _post_callback(factory, view, infra, "anything")
    assert response.status_code == 403
    auth.assert_not_called()


@pytest.mark.parametrize("mode,is_mock,expected_status,refusal", [
    ("prod", True, 409, DEMO_INFRASTRUCTURE_MESSAGE),
    ("dev", False, 400, "Refusing mock AssumeRole against a real infrastructure"),
])
def test_mode_and_mock_flag_must_agree_and_the_token_survives_a_refusal(
    factory, view, make_infra, monkeypatch, mode, is_mock, expected_status, refusal,
):
    from api.models.infrastructure import Infrastructure

    infra = make_infra(code="123456789012")
    Infrastructure.objects.filter(id=infra.id).update(is_mock=is_mock)
    infra.refresh_from_db()
    token = infra.issue_onboarding_token()
    _with_mode(monkeypatch, mode)

    with patch("api.services.infra_queue.InfraQueue") as queue:
        response = _post_callback(factory, view, infra, token)

    assert response.status_code == expected_status
    assert refusal in str(response.data)
    queue.enqueue_provision.assert_not_called()
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None
    assert infra.is_cloud_authenticated is False


def test_the_burn_is_atomic_so_a_racing_second_claim_never_authenticates(make_infra):
    from api.models.infrastructure import Infrastructure
    from api.services.onboarding import (
        OnboardingTokenClaimFailed,
        claim_and_authenticate,
    )
    from django.utils import timezone

    infra = make_infra(code="123456789012")
    infra.issue_onboarding_token()
    Infrastructure.objects.filter(id=infra.id).update(onboarding_token_used_at=timezone.now())

    with _authenticated_by_seam() as auth, pytest.raises(OnboardingTokenClaimFailed):
        claim_and_authenticate(infra)
    auth.assert_not_called()
