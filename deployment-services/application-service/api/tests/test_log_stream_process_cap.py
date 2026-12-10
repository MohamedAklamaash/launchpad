"""Each gunicorn worker refuses a new SSE log stream once it holds
LOG_STREAM_MAX_PER_PROCESS of them, so streams can never occupy every pool thread and
starve ordinary requests (including the healthcheck)."""
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from rest_framework.test import APIRequestFactory, force_authenticate
from shared.sse.process_slots import (
    STREAM_SLOTS,
    ProcessStreamSlots,
    SlotReleasingStream,
    default_stream_cap,
)


def test_slots_refuse_past_the_limit_and_free_on_release():
    slots = ProcessStreamSlots()
    assert slots.try_acquire(2) and slots.try_acquire(2)
    assert not slots.try_acquire(2)
    slots.release()
    assert slots.try_acquire(2)


def test_a_stream_closed_before_it_ever_starts_still_frees_its_slot_exactly_once():
    released = MagicMock()
    stream = SlotReleasingStream(iter([b"a"]), released)
    stream.close()
    stream.close()
    released.assert_called_once()


def test_a_fully_consumed_stream_frees_its_slot_and_closes_the_inner_generator():
    finished = []

    def gen():
        try:
            yield b"a"
        finally:
            finished.append(True)

    released = MagicMock()
    stream = SlotReleasingStream(gen(), released)
    assert list(stream) == [b"a"]
    stream.close()
    released.assert_called_once()
    assert finished == [True]


@pytest.mark.parametrize("threads,cap", [(32, 24), (16, 12), (8, 4), (4, 1), (1, 1)])
def test_the_default_cap_always_leaves_threads_for_other_requests(threads, cap):
    assert default_stream_cap(threads) == cap
    assert cap < threads or threads == 1


def _request(path):
    request = APIRequestFactory().get(path)
    force_authenticate(request, user=SimpleNamespace(id=uuid.uuid4(), is_authenticated=True, org_id=None))
    return request


@pytest.fixture
def runtime(monkeypatch, settings, schema_db):
    from api.views import runtime_logs as view

    settings.LOG_STREAM_MAX_PER_PROCESS = 1
    released = MagicMock()
    ctx = SimpleNamespace(infra=SimpleNamespace(id=uuid.uuid4()), compute_type="ecs_fargate", close=MagicMock())
    monkeypatch.setattr(view, "customer_call_budget", lambda *a, **k: None)
    monkeypatch.setattr(view, "acquire_concurrency_slot", lambda *a, **k: True)
    monkeypatch.setattr(view, "release_concurrency_slot", released)
    monkeypatch.setattr(view, "record_access", lambda **k: None)
    monkeypatch.setattr(type(view.runtime_logs_service), "open_stream", lambda self, **k: ctx)
    return SimpleNamespace(
        call=lambda: view.runtime_logs_stream(_request("/x/"), app_id=uuid.uuid4()),
        released=released, ctx=ctx,
    )


@pytest.mark.django_db
def test_runtime_stream_past_the_cap_is_503_and_gives_back_everything_it_took(runtime):
    first = runtime.call()
    assert first.status_code == 200 and first.streaming

    refused = runtime.call()
    assert refused.status_code == 503
    assert refused["Retry-After"] == "5"
    runtime.released.assert_called_once()
    runtime.ctx.close.assert_called_once()

    first.close()
    assert STREAM_SLOTS.open == 0
    assert runtime.call().status_code == 200


@pytest.fixture
def build(monkeypatch, settings, schema_db):
    from api.views import build_logs as view

    settings.LOG_STREAM_MAX_PER_PROCESS = 1
    released = MagicMock()
    ctx = SimpleNamespace(app=SimpleNamespace(infrastructure_id=uuid.uuid4()), build_id="b")
    monkeypatch.setattr(view, "customer_call_budget", lambda *a, **k: None)
    monkeypatch.setattr(view, "acquire_concurrency_slot", lambda *a, **k: True)
    monkeypatch.setattr(view, "release_concurrency_slot", released)
    monkeypatch.setattr(view, "record_access", lambda **k: None)
    monkeypatch.setattr(type(view.build_logs_service), "open_stream", lambda self, **k: ctx)
    return SimpleNamespace(
        call=lambda: view.build_logs_stream(_request("/x/"), app_id=uuid.uuid4(), deployment_id=uuid.uuid4()),
        released=released,
    )


@pytest.mark.django_db
def test_build_stream_past_the_cap_is_503_and_releases_the_user_slot(build):
    first = build.call()
    assert first.status_code == 200 and first.streaming
    refused = build.call()
    assert refused.status_code == 503
    build.released.assert_called_once()
    first.close()
    assert STREAM_SLOTS.open == 0
