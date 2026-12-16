import functools
import hashlib
import json
from pathlib import Path

POLICY_PATH = Path(__file__).resolve().parent / "policy.json"

COMPUTE_TYPES = tuple(json.loads(POLICY_PATH.read_text())["compute_type_actions"])
DEFAULT_COMPUTE_TYPE = "container_apps"

ROLE_NAME_PLACEHOLDER = "__LAUNCHPAD_ROLE_NAME__"
SCOPE_PLACEHOLDER = "__LAUNCHPAD_SCOPE__"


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
        raise ValueError(f"unknown Azure compute type {compute_type!r}; expected one of {COMPUTE_TYPES}")


def role_name_prefix() -> str:
    return load()["role_name_prefix"]


def actions(compute_type: str) -> list[str]:
    _check_compute_type(compute_type)
    raw = load()
    entries = raw["actions"] + raw["compute_type_actions"].get(compute_type, [])
    return sorted({entry["action"] for entry in entries})


def compute_actions(compute_type: str) -> list[str]:
    """The actions only this compute type adds: their presence in an existing role marks a
    resource group already serving it, for roles created before the served-types tag existed."""
    _check_compute_type(compute_type)
    return sorted({entry["action"] for entry in load()["compute_type_actions"].get(compute_type, [])})


def document(compute_type: str) -> dict:
    return {
        "Name": ROLE_NAME_PLACEHOLDER,
        "IsCustom": True,
        "Description": load()["description"],
        "Actions": actions(compute_type),
        "NotActions": [],
        "DataActions": data_actions(compute_type),
        "NotDataActions": [],
        "AssignableScopes": [SCOPE_PLACEHOLDER],
    }


def document_json(compute_type: str) -> str:
    return json.dumps(document(compute_type), indent=2)


def document_hash(compute_type: str) -> str:
    return hashlib.sha256(document_json(compute_type).encode()).hexdigest()


def _with_condition(document_by_type: dict) -> dict:
    return {**document_by_type, "role_assignment_condition": role_assignment_condition(),
            **({"discovery": discovery()} if "discovery" in load() else {})}


def content_hash() -> str:
    grants = _with_condition({compute_type: document(compute_type) for compute_type in COMPUTE_TYPES})
    return hashlib.sha256(json.dumps(grants, sort_keys=True).encode()).hexdigest()


def required_version_for(compute_type: str) -> int:
    _check_compute_type(compute_type)
    current = document_hash(compute_type)
    matching = [int(v) for v, h in document_hashes().get(compute_type, {}).items() if h == current]
    return min(matching) if matching else current_version()


def web_identity_trust() -> dict:
    """The federated identity credential the script puts on the customer's app: Launchpad's issuer,
    subject <subject_prefix><infrastructure id>, this audience. Tokens and script read the same data."""
    return dict(load()["web_identity_trust"])


def data_actions(compute_type: str) -> list[str]:
    _check_compute_type(compute_type)
    raw = load()
    entries = raw.get("data_actions", []) + raw.get("compute_type_data_actions", {}).get(compute_type, [])
    return sorted({entry["action"] for entry in entries})


def assignable_roles() -> list[dict]:
    return [dict(role) for role in load().get("role_assignment_condition", {}).get("assignable_roles", [])]


def role_assignment_condition() -> str:
    """The ABAC condition (version 2.0) on Launchpad's own role assignment: its roleAssignments write and
    delete are allowed only for the built-in roles in assignable_roles."""
    ids = ", ".join(role["id"] for role in assignable_roles())
    return (
        "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR "
        f"(@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {{{ids}}})) AND "
        "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR "
        f"(@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {{{ids}}}))"
    )


def discovery() -> dict:
    """Read-only inventory: which GETs the dashboard makes in the resource group and the action each
    relies on. Data for the adapter, the docs and the /security summary; no secrets are ever read."""
    return json.loads(json.dumps(load()["discovery"]))


def discovery_actions() -> list[str]:
    return sorted({read["action"] for read in load()["discovery"]["reads"]})
