import functools
import hashlib
import json
from pathlib import Path

POLICY_PATH = Path(__file__).resolve().parent / "policy.json"

COMPUTE_TYPES = ("byo_k8s",)
DEFAULT_COMPUTE_TYPE = "byo_k8s"


@functools.lru_cache(maxsize=1)
def load() -> dict:
    return json.loads(POLICY_PATH.read_text())


def current_version() -> int:
    return int(load()["version"])


def version_hashes() -> dict[str, str]:
    return dict(load()["version_hashes"])


def document_hashes() -> dict[str, dict[str, str]]:
    return json.loads(json.dumps(load()["document_hashes"]))


def _check_compute_type(compute_type: str) -> None:
    if compute_type not in COMPUTE_TYPES:
        raise ValueError(f"unknown Kubernetes compute type {compute_type!r}; expected one of {COMPUTE_TYPES}")


def names() -> dict[str, str]:
    return dict(load()["names"])


def rules() -> list[dict]:
    return [_rule(rule) for rule in load()["rules"]]


def _rule(rule: dict) -> dict:
    rendered = {"apiGroups": [rule["api_group"]], "resources": sorted(rule["resources"]), "verbs": sorted(rule["verbs"])}
    if rule.get("resource_names"):
        rendered["resourceNames"] = sorted(rule["resource_names"])
    return rendered


def discovery() -> dict:
    """Read-only inventory data: the namespace reads rely on rules(); the cluster-wide reads need the
    optional ClusterRole in cluster_rules, which the script creates only with --discovery."""
    return json.loads(json.dumps(load()["discovery"]))


def discovery_rules() -> list[dict]:
    """The optional launchpad-discovery ClusterRole, get and list only. Deliberately not part of
    rules(): cluster.probe() checks rules() and must never report these as missing."""
    return [_rule(rule) for rule in load()["discovery"]["cluster_rules"]]


def document(compute_type: str) -> dict:
    _check_compute_type(compute_type)
    return {"names": names(), "rules": rules(), "discovery": discovery()}


def document_json(compute_type: str) -> str:
    return json.dumps(document(compute_type), indent=2, sort_keys=True)


def document_hash(compute_type: str) -> str:
    return hashlib.sha256(document_json(compute_type).encode()).hexdigest()


def content_hash() -> str:
    grants = {compute_type: document(compute_type) for compute_type in COMPUTE_TYPES}
    return hashlib.sha256(json.dumps(grants, sort_keys=True).encode()).hexdigest()


def required_version_for(compute_type: str) -> int:
    _check_compute_type(compute_type)
    current = document_hash(compute_type)
    matching = [int(v) for v, h in document_hashes().get(compute_type, {}).items() if h == current]
    return min(matching) if matching else current_version()
