import functools
import hashlib
import json
from pathlib import Path

POLICY_PATH = Path(__file__).resolve().parent / "policy.json"

COMPUTE_TYPES = tuple(json.loads(POLICY_PATH.read_text())["compute_type_deployer_roles"])
DEFAULT_COMPUTE_TYPE = "cloud_run"


@functools.lru_cache(maxsize=1)
def load() -> dict:
    return json.loads(POLICY_PATH.read_text())


def current_version() -> int:
    return int(load()["version"])


def version_hashes() -> dict[str, str]:
    return dict(load()["version_hashes"])


def document_hashes() -> dict[str, dict[str, str]]:
    return json.loads(json.dumps(load()["document_hashes"]))


def _roles(entries: list[dict]) -> list[str]:
    return sorted(entry["role"] for entry in entries)


def _check_compute_type(compute_type: str) -> None:
    if compute_type not in COMPUTE_TYPES:
        raise ValueError(f"unknown GCP compute type {compute_type!r}; expected one of {COMPUTE_TYPES}")


def apis() -> list[str]:
    return sorted(entry["api"] for entry in load()["apis"])


def service_account_ids() -> dict[str, str]:
    return {name: spec["id"] for name, spec in load()["service_accounts"].items()}


def deployer_project_roles(compute_type: str) -> list[str]:
    _check_compute_type(compute_type)
    raw = load()
    return sorted(set(_roles(raw["deployer_project_roles"])
                      + _roles(raw["compute_type_deployer_roles"].get(compute_type, []))))


def compute_deployer_roles(compute_type: str) -> list[str]:
    """The deployer roles only this compute type adds: their presence marks a project already
    serving it, for identities onboarded before the served-types record existed."""
    _check_compute_type(compute_type)
    return _roles(load()["compute_type_deployer_roles"].get(compute_type, []))


def runtime_project_roles(compute_type: str) -> list[str]:
    _check_compute_type(compute_type)
    raw = load()
    return sorted(set(_roles(raw["runtime_project_roles"])
                      + _roles(raw["compute_type_runtime_roles"].get(compute_type, []))))


def deployer_roles_on_runtime_sa() -> list[str]:
    return _roles(load()["deployer_roles_on_runtime_sa"])


def document(compute_type: str) -> dict:
    return {
        "apis": apis(),
        "service_accounts": service_account_ids(),
        "deployer_project_roles": deployer_project_roles(compute_type),
        "deployer_roles_on_runtime_sa": deployer_roles_on_runtime_sa(),
        "runtime_project_roles": runtime_project_roles(compute_type),
    }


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
