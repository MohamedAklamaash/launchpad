"""GitHub delivers from a small IP pool and never retries a 429; the per-app HMAC is the
control on the webhook route, so the per-IP limiter must skip it."""
from constants import is_rate_limit_exempt


def test_github_webhook_is_exempt():
    assert is_rate_limit_exempt("POST", "/api/webhooks/github/018e1234-abcd-7000-8000-000000000001") is True


def test_other_webhook_like_paths_are_not_exempt():
    assert is_rate_limit_exempt("POST", "/api/webhooks/other/1") is False
    assert is_rate_limit_exempt("POST", "/api/applications/webhooks/github/1") is False
