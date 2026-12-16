import functools
import hashlib
import json
from pathlib import Path

POLICY_PATH = Path(__file__).resolve().parent / "policy.json"
PROJECT_PLACEHOLDER = "__LAUNCHPAD_PROJECT_ID__"
CUSTOM_ROLE_PREFIX = f"projects/{PROJECT_PLACEHOLDER}/roles/"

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


def _deployer_entries(compute_type: str) -> list[dict]:
    raw = load()
    return raw["deployer_project_roles"] + raw["compute_type_deployer_roles"].get(compute_type, [])


def deployer_role_conditions(compute_type: str) -> dict[str, dict]:
    """Role -> {title, description, expression} for the roles (deployer's and runtime's) bound with a
    condition. The script binds a role with its condition whichever account gets it."""
    _check_compute_type(compute_type)
    raw = load()
    conditions = raw.get("conditions", {})
    entries = _deployer_entries(compute_type) + raw["runtime_project_roles"] \
        + raw["compute_type_runtime_roles"].get(compute_type, [])
    return {e["role"]: conditions[e["condition"]] for e in entries if "condition" in e}


def custom_role_id(role: str) -> str | None:
    return role[len(CUSTOM_ROLE_PREFIX):] if role.startswith(CUSTOM_ROLE_PREFIX) else None


def custom_roles(compute_type: str) -> dict[str, dict]:
    """Project custom roles the deployer roles of this compute type refer to."""
    defined = load().get("custom_roles", {})
    ids = [custom_role_id(role) for role in deployer_project_roles(compute_type)]
    return {i: {**defined[i], "permissions": sorted(defined[i]["permissions"])} for i in ids if i}


def all_custom_roles() -> dict[str, dict]:
    return dict(load().get("custom_roles", {}))


def all_conditions() -> dict[str, dict]:
    return dict(load().get("conditions", {}))


def runtime_project_roles(compute_type: str) -> list[str]:
    _check_compute_type(compute_type)
    raw = load()
    return sorted(set(_roles(raw["runtime_project_roles"])
                      + _roles(raw["compute_type_runtime_roles"].get(compute_type, []))))


def deployer_roles_on_runtime_sa() -> list[str]:
    return _roles(load()["deployer_roles_on_runtime_sa"])


def document(compute_type: str) -> dict:
    # Only present when non-empty, so compute types without them keep their released hashes.
    extras = {
        "deployer_role_conditions": deployer_role_conditions(compute_type),
        "custom_roles": custom_roles(compute_type),
    }
    return {
        **{key: value for key, value in extras.items() if value},
        "apis": apis(),
        "service_accounts": service_account_ids(),
        "deployer_project_roles": deployer_project_roles(compute_type),
        "deployer_roles_on_runtime_sa": deployer_roles_on_runtime_sa(),
        "runtime_project_roles": runtime_project_roles(compute_type),
        **({"web_identity_trust": load()["web_identity_trust"]} if "web_identity_trust" in load() else {}),
        **({"build": load()["build"]} if "build" in load() else {}),
        **({"discovery": load()["discovery"]} if "discovery" in load() else {}),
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


def web_identity_trust() -> dict:
    """The keyless binding create_gcp_service_account.sh sets up and the broker relies on: the pool, one
    provider per infrastructure (prefix + sha256 of the full infrastructure id), the exact subject the
    provider's attribute condition pins, and the Terraform state bucket (prefix + sha256 of the project)."""
    return json.loads(json.dumps(load()["web_identity_trust"]))


def _digest(value: str, length: int) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:length]


def provider_id(infra_id) -> str:
    trust = load()["web_identity_trust"]
    return f"{trust['provider_prefix']}{_digest(str(infra_id), trust['provider_hash_length'])}"


def subject(infra_id) -> str:
    return f"{load()['web_identity_trust']['subject_prefix']}{infra_id}"


def attribute_condition(infra_id) -> str:
    return f"assertion.sub == '{subject(infra_id)}'"


def state_bucket(project_id: str) -> str:
    trust = load()["web_identity_trust"]
    return f"{trust['state_bucket_prefix']}{_digest(project_id, trust['state_bucket_hash_length'])}"


def state_bucket_roles() -> list[str]:
    return _roles(load()["web_identity_trust"]["state_bucket_roles"])


def build() -> dict:
    """In-account image builds: launchpad-builder's grants and the source bucket the script creates."""
    return json.loads(json.dumps(load()["build"]))


def build_bucket(project_id: str) -> str:
    spec = load()["build"]
    return f"{spec['source_bucket_prefix']}{_digest(project_id, spec['source_bucket_hash_length'])}"


def build_roles(key: str) -> list[str]:
    return _roles(load()["build"][key])


def discovery() -> dict:
    """Read-only inventory: which list/get calls the dashboard makes in the project and the grant each
    relies on. Data for the adapter, the docs and the /security summary; no secrets are ever read."""
    return json.loads(json.dumps(load()["discovery"]))
