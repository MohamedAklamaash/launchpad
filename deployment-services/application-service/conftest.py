import json
import os
import sys
from types import SimpleNamespace

import django
import pytest

sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "test_settings")


def pytest_configure(config):
    django.setup()


@pytest.fixture(autouse=True)
def no_real_broker(monkeypatch):
    from shared.resilience.amqp import ResilientPikaProducer

    published: list[SimpleNamespace] = []

    def _fake_connect(self):
        self.connection = None
        self.channel = None

    def _fake_publish(self, routing_key, body, properties=None):
        serialized = json.dumps(body) if not isinstance(body, (str, bytes)) else body
        published.append(SimpleNamespace(routing_key=routing_key, body=serialized, properties=properties))

    monkeypatch.setattr(ResilientPikaProducer, "connect", _fake_connect)
    monkeypatch.setattr(ResilientPikaProducer, "publish", _fake_publish)
    return published


@pytest.fixture(autouse=True)
def unlimited_build_budget(monkeypatch):
    monkeypatch.setattr(
        "api.services.application_deployment_service.ApplicationDeploymentService"
        "._enforce_build_budgets",
        lambda self, application: None,
    )
    monkeypatch.setattr(
        "api.services.application_deployment_service.ApplicationDeploymentService"
        "._release_build_concurrency_slot",
        lambda self, key: None,
    )


@pytest.fixture(autouse=True)
def no_real_alert_redis(monkeypatch):
    from api.services import app_alerts

    class _Silent:
        def set(self, *args, **kwargs):
            return True

        def incr(self, key):
            return 1

        def expire(self, key, seconds):
            return True

    monkeypatch.setattr(app_alerts, "_dedupe_redis", lambda: _Silent())
    monkeypatch.setattr(app_alerts, "_queue", lambda: object())
    monkeypatch.setattr(app_alerts, "enqueue_infra_notification", lambda client, payload: "job")


@pytest.fixture(autouse=True)
def unlimited_deploy_quota(monkeypatch):
    monkeypatch.setattr("api.services.deploy_quota.charge", lambda rules, subjects: None)


@pytest.fixture(scope="session")
def django_db_setup(django_db_blocker):
    from django.conf import settings
    from django.db import connection

    settings.MIGRATION_MODULES = {"api": None}

    with django_db_blocker.unblock():
        connection.creation.create_test_db(verbosity=0, autoclobber=True)
        yield
        connection.creation.destroy_test_db(":memory:", verbosity=0)


@pytest.fixture
def schema_db(django_db_setup, db):
    yield


@pytest.fixture
def platform_builder_mock_mode(monkeypatch):
    from types import SimpleNamespace

    import api.builds.registry as build_registry_mod
    import aws.github_source as github_source_mod
    import aws.session as aws_session_mod

    dev = SimpleNamespace(mode="dev", aws_access_key_id="x", aws_secret_access_key="y")
    monkeypatch.setattr(aws_session_mod, "app_config", dev)
    monkeypatch.setattr(build_registry_mod, "app_config", dev)
    monkeypatch.setattr(github_source_mod, "app_config", dev)
    monkeypatch.setenv("PLATFORM_BUILDER_SOURCE_BUCKET", "launchpad-platform-builder-sources")


@pytest.fixture(autouse=True, scope="session")
def _default_organization_id():
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from django.db.models.signals import pre_save
    from shared.utils.org_id import personal_org_id

    def stamp_infrastructure(sender, instance, **_):
        if instance.organization_id is None:
            instance.organization_id = personal_org_id(instance.user_id)

    def stamp_application(sender, instance, **_):
        if instance.organization_id is None:
            instance.organization_id = instance.infrastructure.organization_id

    pre_save.connect(stamp_infrastructure, sender=Infrastructure, dispatch_uid="test-org-infra", weak=False)
    pre_save.connect(stamp_application, sender=Application, dispatch_uid="test-org-app", weak=False)
