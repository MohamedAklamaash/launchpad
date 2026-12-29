"""Pytest bootstrap for the application-service.

A normal `migrate` cannot run on SQLite because the PRE-EXISTING migration 0005
(`ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, Postgres-only) raises a syntax error
on SQLite — unrelated to the MODE=dev change. To still get DB-backed coverage of
upsert_infrastructure we build the handful of tables we need directly from the
current model state via schema_editor, sidestepping the broken raw-SQL migration.
"""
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
    """Tests must never open a socket to a real RabbitMQ broker.

    A test that exercises a service function without explicitly mocking the producer
    used to call straight through to ResilientPikaProducer.connect()/publish() and land
    real messages on whatever broker happens to be running locally. Patching at the CLASS
    level (not per-instance) covers every ResilientPikaProducer instance regardless of
    when it was constructed, including module-level singletons like `_producer`
    (api/messaging/producer/producer.py), which is created at import time, before this
    fixture ever runs. RABBITMQ_URL is also unroutable in test_settings and connect()
    itself refuses to run under pytest (shared/resilience/amqp.py) — this fixture is the
    primary layer; those are the backstop for anything that bypasses it.

    Returns the list of recorded publishes (routing_key, body, properties) so a test that
    wants to assert on what would have been published can use this fixture directly.
    """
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
    """Every deploy now runs the platform build step, which charges F7 ticket 7's
    Redis-backed per-user budget and per-infra concurrency slot first. Tests must not
    depend on Redis being reachable (CI has none), so the gate is a no-op by default;
    test_platform_build_limits.py overrides this fixture to exercise the real wiring."""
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
    """Failed-deploy paths queue alert emails; tests must not open Redis sockets for that."""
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
    """Create an empty test database WITHOUT running migrations.

    pytest-django's default setup runs `migrate`, which fails on the pre-existing
    Postgres-only migration 0005. We disable migrations for the `api` app (so
    create_test_db won't run the broken raw SQL) and let per-test fixtures build
    only the tables they need from model state via schema_editor.
    """
    from django.conf import settings
    from django.db import connection

    # MigrationLoader treats a None target as "no migrations" for that app.
    settings.MIGRATION_MODULES = {"api": None}

    with django_db_blocker.unblock():
        connection.creation.create_test_db(verbosity=0, autoclobber=True)
        yield
        connection.creation.destroy_test_db(":memory:", verbosity=0)


@pytest.fixture
def schema_db(django_db_setup, db):
    """DB is built from model state (migrations disabled in django_db_setup).

    All api tables exist via syncdb. Depending on `db` runs each test inside a
    transaction that is rolled back, so rows never leak between tests: without it, a
    test's result depends on which tests ran before it in the same process, which breaks
    under pytest-xdist and sharding.
    """
    yield


@pytest.fixture
def platform_builder_mock_mode(monkeypatch):
    """Routes the build registry to its simulated builder for a test that drives
    ApplicationDeploymentService.deploy_application through MockSession without hitting
    GitHub or real AWS, and without patching start_build/wait_for_build itself.

    Setting `Infrastructure.is_mock = True` alone is NOT enough: aws/session.py's
    gate_mismatch (called by api/builds/registry.py:start_build) treats an is_mock infra
    running under a non-dev MODE as a *mismatch* to refuse, not a silent mock, and
    test_settings.py deliberately pins MODE=prod. So every module that reads
    `app_config.mode` on this path has to agree it's "dev" too."""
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
    """organization_id is NOT NULL and every production create path stamps it. Tests that
    build rows directly would each have to repeat that; this stamps the same defaults at
    save time and leaves an explicit value alone."""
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
