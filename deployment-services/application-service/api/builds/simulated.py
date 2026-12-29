"""Demo-mode builds: the same handle and result shape as a real build, with nothing fetched
from GitHub, uploaded or pushed. The build-logs API renders this build's lines itself."""
import hashlib
import logging
import os
import tempfile

from aws.github_source import fetch_source_tarball

from api.builds.port import MOCK_TASK_ID_PREFIX, BuildBackend, BuildHandle, BuildResult

logger = logging.getLogger(__name__)


class SimulatedBuilder(BuildBackend):
    id = "simulated"
    task_prefix = MOCK_TASK_ID_PREFIX
    supports_buildpacks = True

    def start(self, application, infrastructure, environment, build) -> BuildHandle:
        logger.warning(
            "MOCK image build started in dev mode (nothing is built or pushed)",
            extra={"infra_id": str(infrastructure.id), "build_id": build.build_id, "is_mock": True},
        )
        with tempfile.TemporaryDirectory(prefix="lp-build-mock-") as tmp_dir:
            fetch_source_tarball(application, build.sha, os.path.join(tmp_dir, "source.tar.gz"))
        return BuildHandle(
            build_id=build.build_id,
            task_ref=f"{MOCK_TASK_ID_PREFIX}{build.build_id}",
            infrastructure=infrastructure,
            application_id=str(application.id),
            repository_name=build.repository_name,
            image_tag=build.image_tag,
            sha=build.sha,
            destination=build.destination,
            is_mock=True,
        )

    def wait(self, handle: BuildHandle, timeout: int) -> BuildResult:
        seed = f"{handle.application_id}:{handle.build_id}"
        digest = "sha256:" + hashlib.sha256(seed.encode()).hexdigest()
        return BuildResult(image_tag=handle.image_tag, resolved_sha=handle.sha, image_digest=digest)
