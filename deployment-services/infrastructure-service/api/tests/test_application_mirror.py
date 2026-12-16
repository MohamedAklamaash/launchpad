"""Production bug (2026-12): a dead application-events consumer missed application.deleted, so
the stale Application mirror made infrastructure delete answer 409 "applications still exist"
forever. Delete now reconciles the mirror against application-service, and fails closed when it
cannot."""

import sys
import types
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.real_application_mirror


@pytest.fixture(autouse=True)
def _stub_infra_queue():
    previous = sys.modules.get("api.services.infra_queue")
    fake = types.ModuleType("api.services.infra_queue")
    fake.InfraQueue = MagicMock()
    sys.modules["api.services.infra_queue"] = fake
    try:
        yield fake.InfraQueue
    finally:
        if previous is not None:
            sys.modules["api.services.infra_queue"] = previous
        else:
            sys.modules.pop("api.services.infra_queue", None)


@pytest.fixture
def infra(db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t", role="super_admin")
    infra = Infrastructure.objects.create(
        user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws", max_cpu=1024, max_memory=512,
        code="123456789012", is_cloud_authenticated=True,
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE")
    return infra


@pytest.fixture
def upstream(monkeypatch):
    """application-service's answer: a list of application rows, or an exception to raise."""
    state = SimpleNamespace(rows=[], error=None, calls=[])

    def fetch(infrastructure_id=None):
        state.calls.append(infrastructure_id)
        if state.error:
            raise state.error
        return [r for r in state.rows if not infrastructure_id or r["infrastructure_id"] == str(infrastructure_id)]

    monkeypatch.setattr("api.services.application_mirror.fetch_upstream_applications", fetch)
    return state


def _row(infra_id, app_id=None, name="web"):
    return {"id": app_id or str(uuid.uuid4()), "infrastructure_id": str(infra_id), "name": name,
            "user_id": str(uuid.uuid4()), "alloted_cpu": 256.0, "alloted_memory": 512.0}


def _mirror(infra_id, app_id=None):
    from api.models import Application

    return Application.objects.create(id=app_id or str(uuid.uuid4()), infrastructure_id=str(infra_id), name="old",
                                      user_id=str(uuid.uuid4()))


def _delete(infra):
    from api.services.infrastructure import InfrastructureService

    with patch("api.services.infrastructure.InfraQueue") as queue, \
            patch("api.messaging.producer.producer.infra_producer"):
        queue.enqueue_destroy.return_value = True
        return InfrastructureService().delete_infrastructure(infra.user_id, infra.id)


def test_a_stale_mirror_row_no_longer_blocks_delete(infra, upstream):
    from api.models import Application

    _mirror(infra.id)
    assert _delete(infra) is True
    assert not Application.objects.filter(infrastructure_id=str(infra.id)).exists()
    assert upstream.calls == [infra.id]


def test_a_live_application_still_blocks_delete(infra, upstream):
    app_id = str(uuid.uuid4())
    _mirror(infra.id, app_id)
    upstream.rows = [_row(infra.id, app_id)]
    with pytest.raises(ValueError, match="1 application"):
        _delete(infra)


def test_an_application_the_mirror_never_heard_of_blocks_delete(infra, upstream):
    from api.models import Application

    upstream.rows = [_row(infra.id)]
    with pytest.raises(ValueError, match="still exist"):
        _delete(infra)
    assert Application.objects.filter(infrastructure_id=str(infra.id)).count() == 1


def test_delete_fails_closed_when_application_service_is_unreachable(infra, upstream):
    from api.services.application_mirror import ApplicationMirrorUnavailable

    _mirror(infra.id)
    upstream.error = ApplicationMirrorUnavailable("application-service unreachable: ConnectionError")
    with pytest.raises(ValueError, match="could not confirm"):
        _delete(infra)


def test_reconcile_all_repairs_every_infrastructure_and_keeps_rows_added_during_the_read(db, upstream, monkeypatch):
    from api.models import Application
    from api.services import application_mirror

    infra_a, infra_b = uuid.uuid4(), uuid.uuid4()
    stale = _mirror(infra_a)
    kept = _mirror(infra_b)
    upstream.rows = [_row(infra_b, kept.id, name="renamed"), _row(infra_a)]
    raced = str(uuid.uuid4())

    def fetch_while_an_event_lands(infrastructure_id=None):
        Application.objects.create(id=raced, infrastructure_id=str(infra_a), name="new", user_id="u")
        return upstream.rows

    monkeypatch.setattr(application_mirror, "fetch_upstream_applications", fetch_while_an_event_lands)
    result = application_mirror.reconcile()

    assert (result.upstream, result.added, result.removed) == (2, 1, 1)
    assert not Application.objects.filter(id=stale.id).exists()
    assert Application.objects.get(id=kept.id).name == "renamed"
    assert Application.objects.filter(id=raced).exists(), "a row consumed mid-read is not undone"


@pytest.mark.parametrize("response,error", [
    (SimpleNamespace(status_code=503, json=dict), "HTTP 503"),
    (SimpleNamespace(status_code=200, json=lambda: {"nope": []}), "unreadable"),
])
def test_fetch_turns_bad_answers_into_unavailable(monkeypatch, response, error):
    from api.services import application_mirror

    client = MagicMock()
    client.get.return_value = response
    monkeypatch.setattr(application_mirror, "ResilientHttpClient", lambda **kw: client)
    with pytest.raises(application_mirror.ApplicationMirrorUnavailable, match=error):
        application_mirror.fetch_upstream_applications("x")


def test_fetch_sends_the_internal_token_and_the_filter(monkeypatch, settings):
    from api.services import application_mirror

    settings.INTERNAL_AUTH_TOKEN = "tok"
    client = MagicMock()
    client.get.return_value = SimpleNamespace(status_code=200, json=lambda: {"applications": [{"id": "a"}]})
    monkeypatch.setattr(application_mirror, "ResilientHttpClient", lambda **kw: client)

    assert application_mirror.fetch_upstream_applications("infra-1") == [{"id": "a"}]
    path = client.get.call_args.args[0]
    assert path == "/api/v1/internal/applications/mirror/"
    assert client.get.call_args.kwargs["params"] == {"infrastructure_id": "infra-1"}
    assert client.get.call_args.kwargs["headers"] == {"X-INTERNAL-TOKEN": "tok"}
