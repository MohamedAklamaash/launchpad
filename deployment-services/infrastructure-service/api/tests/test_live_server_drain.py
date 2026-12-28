"""The kind lane's agent-mode half serves the real API from the test process. Its teardown failed
once in three runs with "DatabaseWrapper objects created in a thread can only be used in that same
thread": a request that was still being served when LiveServer.stop() returned kept using the shared
in-memory connection while the test database was flushed. stop() must wait for in-flight requests."""
import threading
import time
import urllib.request

import pytest
from django.http import HttpResponse
from django.urls import path

started = threading.Event()
finished = threading.Event()


def slow_view(request):
    started.set()
    time.sleep(1.0)
    finished.set()
    return HttpResponse("ok")


urlpatterns = [path("slow/", slow_view)]


@pytest.fixture
def live(settings, transactional_db):
    from pytest_django.live_server_helper import LiveServer

    settings.ROOT_URLCONF = __name__
    settings.ALLOWED_HOSTS = ["*"]
    settings.STATIC_URL = settings.STATIC_URL or "/static/"
    started.clear()
    finished.clear()
    server = LiveServer("127.0.0.1:0")
    yield server
    if server.thread.is_alive():
        server.stop()


def test_stop_waits_for_a_request_still_being_served(live):
    from api.tests.test_byo_agent_kind_lane import finish_requests_before_stopping

    finish_requests_before_stopping(live)
    client = threading.Thread(target=lambda: urllib.request.urlopen(f"{live.url}/slow/", timeout=10).read(), daemon=True)
    client.start()
    assert started.wait(10), "the request never reached the server"

    live.stop()

    assert finished.is_set(), "stop() returned while the request was still being served"
    client.join(10)
