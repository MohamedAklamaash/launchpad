"""Reads resources.json: what each AWS resource kind costs, how to delete it by hand, and in what order."""
import json
from dataclasses import dataclass
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

CATALOG_PATH = Path(__file__).resolve().parent / "resources.json"


@dataclass(frozen=True)
class Kind:
    kind: str
    label: str
    billable: bool
    usd_per_day: float | None
    price_note: str
    sweep_order: int
    manual: str
    arn_pattern: str = ""


@lru_cache(maxsize=1)
def _catalog() -> tuple[tuple[Kind, ...], Kind]:
    data = json.loads(CATALOG_PATH.read_text())
    kinds = tuple(Kind(**{k: v for k, v in entry.items() if k in Kind.__dataclass_fields__})
                  for entry in data["resources"])
    unknown = Kind(**{k: v for k, v in data["unknown"].items() if k in Kind.__dataclass_fields__})
    return kinds, unknown


def kinds() -> tuple[Kind, ...]:
    return _catalog()[0]


def by_kind(name: str) -> Kind | None:
    """The catalog row for a kind name ('ec2:vpc'), for resources Launchpad knows by id, not by ARN."""
    return next((k for k in kinds() if k.kind == name), None)


def describe(arn: str) -> Kind:
    """The first catalog row whose arn_pattern matches, the same rule as verify_cleanup.sh's case."""
    known, unknown = _catalog()
    return next((k for k in known if fnmatchcase(arn, k.arn_pattern)), unknown)


def arn_region(arn: str) -> str:
    parts = arn.split(":", 5)
    return parts[3] if len(parts) > 3 and parts[3] else "global"


def arn_path(arn: str) -> tuple[str, list[str]]:
    """(resource type, path segments) for an ARN: 'service/<cluster>/<name>' -> ('service',
    [cluster, name]); 'db:<name>' -> ('db', [name]); S3 'arn:aws:s3:::<bucket>' -> ('', [bucket])."""
    resource = arn.split(":", 5)[5] if arn.count(":") >= 5 else arn
    if arn.split(":")[2:3] == ["s3"]:
        return "", [resource]
    slash, colon = resource.find("/"), resource.find(":")
    if slash >= 0 and (colon < 0 or slash < colon):
        kind, _, rest = resource.partition("/")
        return kind, rest.split("/")
    kind, _, rest = resource.partition(":")
    return kind, [rest.removesuffix(":*")]


def manual_command(kind: Kind, arn: str) -> str:
    _, path = arn_path(arn)
    values = {
        "region": arn_region(arn), "arn": arn,
        "r1": path[0] if path else "", "r2": path[1] if len(path) > 1 else "", "r3": "/".join(path[2:]),
    }
    command = kind.manual
    for key, value in values.items():
        command = command.replace("{" + key + "}", value)
    return command
