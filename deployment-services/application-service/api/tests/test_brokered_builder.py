"""Cloud Build / ACR Tasks builds through infrastructure-service's broker: the context-rooted source
tarball, the one-object upload, start, polling, failure summaries, cancellation on timeout and log
reads. Mock-verified: the broker and the upload endpoint are stubbed."""
import io
import tarfile
from types import SimpleNamespace

import pytest

from api.builds import brokered
from api.builds.port import BuildError, BuildRequest

SHA = "a" * 40
DEST = "lpb02f4af344f8.azurecr.io/lp-b02f4af344f8/shop-api:shop-api-" + SHA


def _tarball(path, files):
    with tarfile.open(path, "w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(f"repo-{SHA[:7]}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo(f"repo-{SHA[:7]}/services/api/evil")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(link)


def _names(path):
    with tarfile.open(path, "r:gz") as tar:
        return sorted(m.name for m in tar.getmembers())


def test_the_build_context_becomes_the_tarball_root(tmp_path):
    src, dst = tmp_path / "s.tar.gz", tmp_path / "d.tar.gz"
    _tarball(src, {"README": b"x", "services/api/Dockerfile": b"FROM node", "services/api/app.js": b"1",
                   "services/web/index.html": b"<p>"})
    dockerfile = brokered.context_tarball(src, dst, "services/api", "services/api/Dockerfile")
    assert dockerfile == "Dockerfile"
    assert _names(dst) == ["Dockerfile", "app.js"], "only the context, no links, nothing outside it"


def test_a_missing_dockerfile_fails_before_anything_is_uploaded(tmp_path):
    src = tmp_path / "s.tar.gz"
    _tarball(src, {"app.js": b"1"})
    with pytest.raises(BuildError, match="Dockerfile was not found"):
        brokered.context_tarball(src, tmp_path / "d.tar.gz", "", "Dockerfile")


class FakeBroker:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, infrastructure_id, operation, params):
        self.calls.append((operation, params))
        result = self.responses[operation]
        return result.pop(0) if isinstance(result, list) else result


@pytest.fixture
def broker(monkeypatch):
    def install(responses):
        fake = FakeBroker(responses)
        monkeypatch.setattr(brokered.broker, "run_operation", fake)
        return fake
    return install


def _request():
    return BuildRequest(build_id="0f1e2d3c4b5a69788796a5b4c3d2e1f0", sha=SHA, repository_name="lp-b02f4af344f8",
                        image_tag="shop-api-" + SHA, destination=DEST, build_context="", dockerfile_path="Dockerfile")


def test_start_uploads_once_to_the_brokered_target_then_starts(monkeypatch, broker):
    fake = broker({
        "build_upload": {"upload_url": "https://acr.blob.core.windows.net/s/x?sig=1", "upload_method": "PUT",
                         "upload_headers": {"x-ms-blob-type": "BlockBlob"}, "source": "source/x.tar.gz"},
        "build_start": {"build_ref": "ca1"},
    })
    monkeypatch.setattr(brokered, "fetch_source_tarball",
                        lambda app, sha, dest: _tarball(dest, {"Dockerfile": b"FROM node", "app.js": b"1"}))
    uploads = []

    def request(method, url, data, headers, timeout):
        uploads.append((method, url, headers, len(data.read())))
        return SimpleNamespace(status_code=201)

    monkeypatch.setattr(brokered.requests, "request", request)
    infra = SimpleNamespace(id="infra-1")
    handle = brokered.BrokeredBuilder("acr_tasks").start(SimpleNamespace(id="app-1"), infra, None, _request())
    assert handle.task_ref == "acr_tasks:ca1" and handle.state == {"build_ref": "ca1"}
    assert [c[0] for c in fake.calls] == ["build_upload", "build_start"]
    assert fake.calls[0][1] == {"build_id": "0f1e2d3c4b5a69788796a5b4c3d2e1f0"}
    start = fake.calls[1][1]
    assert start["source"] == "source/x.tar.gz" and start["dockerfile"] == "Dockerfile"
    assert start["image"] == DEST and start["image_name"] == "lp-b02f4af344f8/shop-api:shop-api-" + SHA
    (method, url, headers, size), = uploads
    assert method == "PUT" and url.startswith("https://acr.blob.core.windows.net/") and size > 0
    assert headers == {"x-ms-blob-type": "BlockBlob"}, "no Launchpad credential travels with an Azure upload"


def test_a_gcp_upload_carries_only_the_downscoped_bearer(monkeypatch):
    seen = {}

    def request(method, url, data, headers, timeout):
        seen.update(method=method, headers=headers)
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(brokered.requests, "request", request)
    target = {"upload_url": "https://storage.googleapis.com/upload/storage/v1/b/lp-build-x/o?uploadType=media",
              "upload_method": "POST", "upload_headers": {"Content-Type": "application/gzip"},
              "upload_bearer": "downscoped"}
    path = __file__
    brokered._upload(target, path)
    assert seen == {"method": "POST", "headers": {"Content-Type": "application/gzip", "Authorization": "Bearer downscoped"}}


def test_a_failed_upload_is_named(monkeypatch):
    monkeypatch.setattr(brokered.requests, "request", lambda *a, **k: SimpleNamespace(status_code=403))
    with pytest.raises(BuildError, match=r"Uploading the build source failed \(HTTP 403\)"):
        brokered._upload({"upload_url": "https://x", "upload_method": "PUT"}, __file__)


def _handle():
    return SimpleNamespace(infrastructure=SimpleNamespace(id="infra-1"), task_ref="cloud_build:b1",
                           state={"build_ref": "b1"}, image_tag="t", sha=SHA)


def test_wait_polls_until_the_build_succeeds(broker):
    fake = broker({"build_status": [{"state": "running"}, {"state": "running"},
                                    {"state": "succeeded", "digest": "sha256:" + "d" * 64}]})
    result = brokered.BrokeredBuilder("cloud_build").wait(_handle(), 600, sleep=lambda s: None, clock=lambda: 0)
    assert result.image_digest == "sha256:" + "d" * 64 and result.resolved_sha == SHA
    assert [c[0] for c in fake.calls] == ["build_status"] * 3


def test_a_failed_build_reports_the_log_tail(broker):
    broker({"build_status": {"state": "failed", "detail": "Build step 0 failed"},
            "build_logs": {"entries": [{"message": "Step 1/3 : FROM node"},
                                       {"message": "npm ERR! missing script: build"}]}})
    with pytest.raises(BuildError) as failed:
        brokered.BrokeredBuilder("cloud_build").wait(_handle(), 600, sleep=lambda s: None, clock=lambda: 0)
    assert "npm ERR! missing script: build" in str(failed.value)


def test_a_build_that_runs_too_long_is_cancelled(broker):
    fake = broker({"build_status": {"state": "running"}, "build_cancel": {"cancelled": True}})
    ticks = iter([0, 0, 700])
    with pytest.raises(BuildError, match="was cancelled"):
        brokered.BrokeredBuilder("cloud_build").wait(_handle(), 600, sleep=lambda s: None, clock=lambda: next(ticks))
    assert fake.calls[-1] == ("build_cancel", {"build_ref": "b1"})


def test_logs_read_entries_or_a_log_link_and_page_by_offset(broker, monkeypatch):
    broker({"build_logs": {"entries": [{"message": f"line {i}"} for i in range(5)]}})
    logs = brokered.BrokeredLogs("infra-1")
    first = logs.get_log_events(logGroupName="cloud_build", logStreamName="b1", limit=3)
    assert [e["message"] for e in first["events"]] == ["line 0", "line 1", "line 2"]
    second = logs.get_log_events(logGroupName="cloud_build", logStreamName="b1", limit=3,
                                 nextToken=first["nextForwardToken"])
    assert [e["message"] for e in second["events"]] == ["line 3", "line 4"]
    broker({"build_logs": {"log_link": "https://acr.blob.core.windows.net/logs/ca1.log?sig=1"}})
    monkeypatch.setattr(brokered.requests, "get",
                        lambda url, timeout: SimpleNamespace(status_code=200, text="step 1\nstep 2\n"))
    assert [e["message"] for e in logs.get_log_events("acr_tasks", "ca1", limit=10)["events"]] == ["step 1", "step 2"]


def test_the_log_source_routes_to_the_brokered_reader():
    source = brokered.BrokeredBuilder("acr_tasks").log_source(SimpleNamespace(infrastructure_id="infra-1"),
                                                              "acr_tasks:ca1", None)
    assert source.streams == (("build", "ca1"),) and isinstance(source.logs_client, brokered.BrokeredLogs)
