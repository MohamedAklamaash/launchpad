from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime

OWNERS = ("terraform", "sweep", "access", "data")
STATUSES = ("present", "deleted", "failed", "retained", "manual")
CHECKERS = ("launchpad", "customer_script")


class Retryable(Exception):

    def __init__(self, message: str, retry_after: int = 30):
        super().__init__(message)
        self.retry_after = retry_after


class AccessRequired(RuntimeError):
    pass


class TeardownUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class Resource:
    kind: str
    id: str
    name: str = ""
    location: str = ""
    billable: bool = True
    usd_per_day: float | None = None
    owner: str = "terraform"
    status: str = "present"
    reason: str = ""
    manual_commands: tuple = ()
    link: str = ""

    def __post_init__(self):
        if self.owner not in OWNERS:
            raise ValueError(f"owner must be one of {OWNERS}, got {self.owner!r}")
        if self.status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}, got {self.status!r}")
        object.__setattr__(self, "manual_commands", tuple(self.manual_commands))

    def with_status(self, status: str, reason: str = "") -> Resource:
        return replace(self, status=status, reason=reason or self.reason)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["manual_commands"] = list(self.manual_commands)
        data["type"] = self.kind
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Resource:
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        if "kind" not in values and "type" in data:
            values["kind"] = data["type"]
        return cls(**values)


@dataclass(frozen=True)
class VerifyReport:
    leftovers: tuple = ()
    checked_scopes: tuple = ()
    unchecked_scopes: tuple = ()
    checker: str = "launchpad"
    checked_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def __post_init__(self):
        if self.checker not in CHECKERS:
            raise ValueError(f"checker must be one of {CHECKERS}, got {self.checker!r}")
        object.__setattr__(self, "leftovers", tuple(self.leftovers))
        object.__setattr__(self, "checked_scopes", tuple(self.checked_scopes))
        object.__setattr__(self, "unchecked_scopes", tuple(self.unchecked_scopes))

    @property
    def blocking(self) -> tuple:
        return tuple(r for r in self.leftovers if r.status != "retained")

    @property
    def blocking_launchpad(self) -> tuple:
        return tuple(r for r in self.blocking if r.status != "manual")

    @property
    def launchpad_done(self) -> bool:
        return not self.blocking_launchpad and not self.unchecked_scopes

    @property
    def ok(self) -> bool:
        return not self.blocking and not self.unchecked_scopes

    @property
    def billable_leftovers(self) -> tuple:
        return tuple(r for r in self.leftovers if r.billable)

    @property
    def usd_per_day_total(self) -> float:
        return round(sum(r.usd_per_day or 0.0 for r in self.leftovers), 2)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "leftovers": [r.to_dict() for r in self.leftovers],
            "usd_per_day_total": self.usd_per_day_total,
            "checked_scopes": list(self.checked_scopes),
            "unchecked_scopes": list(self.unchecked_scopes),
            "checker": self.checker,
            "checked_at": self.checked_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> VerifyReport:
        return cls(
            leftovers=tuple(Resource.from_dict(r) for r in data.get("leftovers") or ()),
            checked_scopes=tuple(data.get("checked_scopes") or ()),
            unchecked_scopes=tuple(data.get("unchecked_scopes") or ()),
            checker=data.get("checker") or "launchpad",
            checked_at=data.get("checked_at") or datetime.now(UTC).isoformat(),
        )


@dataclass(frozen=True)
class TeardownOptions:
    retain_snapshots: bool = False


@dataclass
class TeardownContext:
    infra: object
    options: TeardownOptions = field(default_factory=TeardownOptions)
    mock: bool = False
    app_artifacts: list = field(default_factory=list)
    scope_siblings: list = field(default_factory=list)
    emit: Callable[[Resource], None] = lambda resource: None


Step = tuple


class TeardownPort:

    available = True
    legacy_nuke = False
    supports_retained_snapshots = False

    def inventory(self, ctx: TeardownContext) -> list[Resource]:
        raise NotImplementedError

    def destroy(self, ctx: TeardownContext) -> list[Resource]:
        raise NotImplementedError

    def sweep(self, ctx: TeardownContext) -> list[Resource]:
        raise NotImplementedError

    def verify(self, ctx: TeardownContext) -> VerifyReport:
        raise NotImplementedError

    def revoke_access(self, ctx: TeardownContext) -> list[Resource]:
        raise NotImplementedError

    def verify_access_revoked(self, ctx: TeardownContext) -> VerifyReport:
        return VerifyReport(checked_scopes=("access",))

    def steps(self, ctx: TeardownContext) -> list[Step]:
        return [
            ("destroy", "Delete what Terraform created", self.destroy, True),
            ("sweep", "Remove strays found by tag", self.sweep, False),
            ("verify", "Check nothing billable is left", self.verify, False),
            ("revoke_access", "Remove Launchpad's access", self.revoke_access, False),
            ("verify_access_revoked", "Confirm Launchpad's access is gone", self.verify_access_revoked, False),
        ]


class UnavailableTeardown(TeardownPort):
    available = False

    def __init__(self, message: str):
        self.message = message

    def _refuse(self, ctx):
        raise TeardownUnavailable(self.message)

    inventory = destroy = sweep = verify = revoke_access = verify_access_revoked = _refuse


class SimulatedTeardown(TeardownPort):

    supports_retained_snapshots = True

    def __init__(self, resources: Callable[[object], list[Resource]]):
        self._resources = resources

    def inventory(self, ctx):
        return list(self._resources(ctx.infra))

    def _delete(self, ctx, owner):
        done = []
        for resource in self.inventory(ctx):
            if resource.owner == owner:
                deleted = resource.with_status("deleted")
                ctx.emit(deleted)
                done.append(deleted)
        return done

    def destroy(self, ctx):
        return self._delete(ctx, "terraform")

    def sweep(self, ctx):
        return self._delete(ctx, "sweep")

    def verify(self, ctx):
        return VerifyReport(checked_scopes=("simulated",))

    def revoke_access(self, ctx):
        return self._delete(ctx, "access")


class LegacyNukeTeardown(TeardownPort):

    legacy_nuke = True

    def __init__(self, recorded: Callable[[object], list[Resource]]):
        self._recorded = recorded

    def inventory(self, ctx):
        return list(self._recorded(ctx.infra))
