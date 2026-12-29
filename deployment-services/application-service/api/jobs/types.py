from dataclasses import dataclass
from datetime import datetime

SUCCEEDED, FAILED, RUNNING, UNKNOWN = "succeeded", "failed", "running", "unknown"


@dataclass(frozen=True)
class BuiltImage:
    """What a build produced, or what a rollback target recorded: enough for a runner to name the image."""
    tag: str
    resolved_sha: str | None = None
    digest: str | None = None
    build_id: str | None = None
    build_task_id: str | None = None
    destination: str | None = None


@dataclass(frozen=True)
class JobRun:
    started_at: datetime | None
    finished_at: datetime | None
    exit_code: int | None
    status: str

    @property
    def duration_seconds(self) -> int | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return max(0, int((self.finished_at - self.started_at).total_seconds()))

    def as_dict(self) -> dict:
        return {
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "duration_seconds": self.duration_seconds,
            "exit_code": self.exit_code,
            "status": self.status,
        }
