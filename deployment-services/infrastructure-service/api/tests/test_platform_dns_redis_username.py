from unittest.mock import MagicMock, patch

import pytest
from api.services.platform_dns import producer as dns_producer
from django.test import override_settings

INFRA_ID = "01a0eac8-e7fc-7957-a486-739e6c882442"


@pytest.mark.parametrize("username", ["launchpad_dns_writer", None])
def test_coalesce_and_clear_authenticate_with_the_configured_redis_user(username):
    client = MagicMock()
    client.set.return_value = False
    with (
        override_settings(REDIS_USERNAME=username, REDIS_PASSWORD="pw", REDIS_DB=3),
        patch("redis.Redis", return_value=client) as redis_cls,
    ):
        dns_producer.request_dns_reconcile(INFRA_ID)
        dns_producer.clear_reconcile_dedup(INFRA_ID)

    assert redis_cls.call_count == 2
    for call in redis_cls.call_args_list:
        assert call.kwargs["username"] == username
        assert call.kwargs["password"] == "pw"
        assert call.kwargs["db"] == 3


@pytest.mark.parametrize(("raw", "expected"), [("launchpad_dns_writer", "launchpad_dns_writer"), ("", "")])
def test_redis_username_is_read_from_the_environment(monkeypatch, raw, expected):
    from api.common.envs.application import ApplicationConfig

    monkeypatch.setenv("REDIS_USERNAME", raw)
    assert ApplicationConfig.from_env().redis_username == expected
