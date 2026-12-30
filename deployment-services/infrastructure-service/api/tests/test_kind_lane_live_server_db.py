"""The kind lane's agent half serves the real API from the test process while other requests and the
test itself use the database. On the default in-memory SQLite every thread shares one connection and
overlapping transactions fail with "no such savepoint" (reproduced by running this file without
LAUNCHPAD_TEST_DB_FILE). The lane sets that variable, which gives each thread its own connection."""
import os
import threading
import urllib.request

import pytest
from django.db import transaction
from django.http import HttpResponse
from django.urls import path

pytestmark = pytest.mark.skipif(not os.environ.get("LAUNCHPAD_TEST_DB_FILE"), reason="runs in the kind lane, on a file test database")

inside = threading.Barrier(4, timeout=10)


def atomic_view(request):
    from api.models.user import User

    with transaction.atomic():
        User.objects.count()
        try:
            inside.wait()
        except threading.BrokenBarrierError:
            pass
    return HttpResponse("ok")


urlpatterns = [path("atomic/", atomic_view)]


def hit(live, failures):
    try:
        urllib.request.urlopen(f"{live.url}/atomic/", timeout=20).read()
    except Exception as exc:
        failures.append(repr(exc))


@pytest.fixture
def live(settings, transactional_db):
    from pytest_django.live_server_helper import LiveServer

    settings.ROOT_URLCONF = __name__
    settings.ALLOWED_HOSTS = ["*"]
    settings.STATIC_URL = settings.STATIC_URL or "/static/"
    server = LiveServer("127.0.0.1:0")
    server.thread.httpd.daemon_threads = False
    yield server
    server.stop()


def test_concurrent_requests_each_run_their_own_transaction(live):
    failures: list[str] = []
    clients = [threading.Thread(target=hit, args=(live, failures)) for _ in range(4)]
    for c in clients:
        c.start()
    for c in clients:
        c.join(30)
    assert failures == []
