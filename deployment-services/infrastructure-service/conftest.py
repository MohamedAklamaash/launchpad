import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "test_settings")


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


@pytest.fixture(autouse=True, scope="session")
def _drop_the_import_time_memory_connection():
    if os.environ.get("LAUNCHPAD_TEST_DB_FILE"):
        from django.db import connection

        if connection.connection is not None:
            connection.connection.close()
            connection.connection = None
    yield


@pytest.fixture(autouse=True, scope="session")
def _default_organization_id():
    from api.models.database import Database
    from api.models.infrastructure import Infrastructure
    from django.db.models.signals import pre_save
    from shared.utils.org_id import personal_org_id

    def stamp_infrastructure(sender, instance, **_):
        if instance.organization_id is None:
            instance.organization_id = personal_org_id(instance.user_id)

    def stamp_database(sender, instance, **_):
        if instance.organization_id is None:
            instance.organization_id = instance.environment.infrastructure.organization_id

    pre_save.connect(stamp_infrastructure, sender=Infrastructure, dispatch_uid="test-org-infra", weak=False)
    pre_save.connect(stamp_database, sender=Database, dispatch_uid="test-org-db", weak=False)
