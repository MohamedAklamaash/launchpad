import sys
from unittest.mock import patch

import pytest
from django.apps import apps


@pytest.fixture
def ready_with(monkeypatch):
    monkeypatch.setenv("AMQP_CONSUMERS_ENABLED", "true")

    def run(argv):
        monkeypatch.setattr(sys, "argv", argv)
        with (
            patch("api.services.org_flag_guard.enforce_flag_off_safety"),
            patch("api.messaging.consumer.org_consumer.start_org_event_consumer") as org_consumer,
            patch("shared.messaging.consumer_supervisor.start_supervised") as thread,
        ):
            apps.get_app_config("api").ready()
        return thread, org_consumer

    return run


@pytest.mark.parametrize(
    "command",
    [
        "migrate",
        "makemigrations",
        "collectstatic",
        "check",
        "shell",
        "test",
        "apply_dns_writer_grants",
    ],
)
def test_non_serving_commands_start_no_consumers(ready_with, command):
    thread, org_consumer = ready_with(["manage.py", command])

    thread.assert_not_called()
    org_consumer.assert_not_called()


@pytest.mark.parametrize("argv", [["manage.py", "run_worker"], ["gunicorn"]])
def test_serving_processes_still_start_consumers(ready_with, argv):
    thread, org_consumer = ready_with(argv)

    assert thread.call_count == 2
    org_consumer.assert_called_once()


@pytest.mark.parametrize("value", ["false", "FALSE", "0", "off", "no"])
def test_web_processes_with_consumers_disabled_start_none(ready_with, monkeypatch, value):
    monkeypatch.setenv("AMQP_CONSUMERS_ENABLED", value)
    thread, org_consumer = ready_with(
        ["gunicorn", "-c", "shared/gunicorn_conf.py", "core.wsgi:application"]
    )

    thread.assert_not_called()
    org_consumer.assert_not_called()


def test_worker_with_consumers_explicitly_enabled_starts_them(ready_with, monkeypatch):
    monkeypatch.setenv("AMQP_CONSUMERS_ENABLED", "true")
    thread, org_consumer = ready_with(["manage.py", "run_worker"])

    assert thread.call_count == 2
    org_consumer.assert_called_once()
