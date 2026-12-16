import functools
import hashlib
import json
from pathlib import Path

POLICY_PATH = Path(__file__).resolve().parent / "policy.json"

IAM_POLICY_LANGUAGE_VERSION = "2012-10-17"

DEFAULT_COMPUTE_TYPE = "ecs_fargate"

ACCOUNT_ID_PLACEHOLDER = "__LAUNCHPAD_ACCOUNT_ID__"


@functools.lru_cache(maxsize=1)
def load() -> dict:
    return json.loads(POLICY_PATH.read_text())


def version() -> int:
    return int(load()["version"])


def notes() -> list[str]:
    return list(load()["notes"])


def statements() -> list[dict]:
    return json.loads(json.dumps(load()["statements"]))


def compute_type_statements() -> dict[str, list[dict]]:
    return json.loads(json.dumps(load().get("compute_type_statements", {})))


def web_identity_trust() -> dict[str, str]:
    """The keyless trust binding: Launchpad mints tokens with exactly this audience and subject
    prefix, and the script's trust policy conditions require exactly them."""
    return dict(load()["web_identity_trust"])


def version_hashes() -> dict[str, str]:
    return dict(load()["version_hashes"])


def document_hashes() -> dict[str, dict[str, str]]:
    return json.loads(json.dumps(load()["document_hashes"]))


def document(compute_type: str | None = None) -> dict:
    statement_list = statements()
    if compute_type is not None:
        statement_list = statement_list + compute_type_statements().get(compute_type, [])
    return {"Version": IAM_POLICY_LANGUAGE_VERSION, "Statement": statement_list}


def document_json(compute_type: str | None = None) -> str:
    return json.dumps(document(compute_type), indent=2)


def document_hash(compute_type: str | None = None) -> str:
    return hashlib.sha256(document_json(compute_type).encode()).hexdigest()


def required_version_for(compute_type: str) -> int:
    hashes = document_hashes()
    required = None
    previous_hash = None
    for version_str in sorted(hashes, key=int):
        type_hash = hashes[version_str].get(compute_type)
        if type_hash is None:
            continue
        if type_hash != previous_hash:
            required = int(version_str)
            previous_hash = type_hash
    if required is None:
        raise KeyError(f"no recorded document hash for compute_type {compute_type!r}")
    return required


def statements_hash() -> str:
    canonical = json.dumps(
        {"statements": statements(), "compute_type_statements": compute_type_statements(),
         "web_identity_trust": web_identity_trust()},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def grants(action: str) -> bool:
    for statement in statements():
        if statement.get("Effect") != "Allow":
            continue
        granted = statement.get("Action")
        candidates = [granted] if isinstance(granted, str) else granted
        for candidate in candidates:
            if candidate == "*" or candidate == action:
                return True
            if candidate.endswith(":*") and action.startswith(candidate[:-1]):
                return True
    return False
