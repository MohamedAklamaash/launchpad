"""Version gate and generated regions for the GCP and Azure onboarding policies.

    python .../cloud_providers/cloud_policy_generate.py --check   # CI gate
    python .../cloud_providers/cloud_policy_generate.py --write   # after editing a policy.json

Each provider's policy.json is the single source of truth. A released version is bound to a
hash of its effective grants; changing a grant without bumping "version" fails. Regions between
BEGIN GENERATED / END GENERATED markers in the onboarding scripts and docs are rendered from the
data and must not be hand-edited. Stdlib only, no Django: CI runs this without a settings module.
"""

import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]
PROVIDERS = ("gcp", "azure")


def _load_policy_data(provider: str):
    spec = importlib.util.spec_from_file_location(f"_{provider}_policy_data", HERE / provider / "policy_data.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _source_hint(provider: str) -> str:
    return f"deployment-services/infrastructure-service/api/cloud_providers/{provider}/policy.json"


def _markers(comment: str, name: str, provider: str) -> tuple[str, str]:
    if comment == "<!--":
        return (f"<!-- BEGIN GENERATED: {name} — source: {_source_hint(provider)} -->", "<!-- END GENERATED -->")
    return (f"# BEGIN GENERATED: {name} — source: {_source_hint(provider)}", "# END GENERATED")


class DriftError(Exception):
    pass


def _replace_region(text: str, comment: str, name: str, provider: str, body: str, path: Path) -> str:
    begin, end = _markers(comment, name, provider)
    start = text.find(begin)
    if start < 0:
        raise DriftError(f"{path}: missing marker {begin!r}")
    stop = text.find(end, start)
    if stop < 0:
        raise DriftError(f"{path}: missing END marker after {begin!r}")
    return text[: start + len(begin)] + "\n" + body.rstrip("\n") + "\n" + text[stop:]


GCP_SCRIPT = REPO_ROOT / "app_scripts" / "create_gcp_service_account.sh"
AZURE_SCRIPT = REPO_ROOT / "app_scripts" / "create_azure_service_principal.sh"


def _gcp_script_region() -> str:
    gcp = _load_policy_data("gcp")
    raw = gcp.load()
    lines = [
        f"POLICY_VERSION={gcp.current_version()}",
        f'DEPLOYER_SA_ID="{raw["service_accounts"]["deployer"]["id"]}"',
        f'DEPLOYER_SA_NAME="{raw["service_accounts"]["deployer"]["display_name"]}"',
        f'RUNTIME_SA_ID="{raw["service_accounts"]["runtime"]["id"]}"',
        f'RUNTIME_SA_NAME="{raw["service_accounts"]["runtime"]["display_name"]}"',
        f'REQUIRED_APIS="{" ".join(gcp.apis())}"',
        f'DEPLOYER_ROLES_ON_RUNTIME_SA="{" ".join(gcp.deployer_roles_on_runtime_sa())}"',
    ]
    for compute_type in gcp.COMPUTE_TYPES:
        key = compute_type.upper()
        lines.append(f'DEPLOYER_ROLES_{key}="{" ".join(gcp.deployer_project_roles(compute_type))}"')
        lines.append(f'RUNTIME_ROLES_{key}="{" ".join(gcp.runtime_project_roles(compute_type))}"')
    return "\n".join(lines)


def _azure_resource_providers(actions: list[str]) -> list[str]:
    return sorted({action.split("/")[0] for action in actions if action.startswith("Microsoft.")} - {"Microsoft.Resources"})


def _azure_script_region() -> str:
    azure = _load_policy_data("azure")
    lines = [
        f"POLICY_VERSION={azure.current_version()}",
        f'ROLE_NAME_PREFIX="{azure.role_name_prefix()}"',
    ]
    for compute_type in azure.COMPUTE_TYPES:
        key = compute_type.upper()
        lines.append(f'RESOURCE_PROVIDERS_{key}="{" ".join(_azure_resource_providers(azure.actions(compute_type)))}"')
        lines.append(f"ROLE_DEFINITION_{key}=$(cat <<'JSON'")
        lines.append(azure.document_json(compute_type))
        lines.append("JSON")
        lines.append(")")
    return "\n".join(lines)


def targets() -> list[tuple[Path, str, str, str, callable]]:
    return [
        (GCP_SCRIPT, "#", "gcp-policy", "gcp", _gcp_script_region),
        (AZURE_SCRIPT, "#", "azure-policy", "azure", _azure_script_region),
    ]


def _check_versions(provider: str, data) -> list[str]:
    errors = []
    current = str(data.current_version())
    recorded = data.version_hashes().get(current)
    if recorded is None:
        errors.append(f"{provider}: version {current} has no recorded hash; run --write")
    elif recorded != data.content_hash():
        errors.append(
            f"{provider}: grants changed but version {current} is already released. "
            f'Bump "version" to {int(current) + 1} and run --write.'
        )
    for compute_type in data.COMPUTE_TYPES:
        if data.document_hashes().get(compute_type, {}).get(current) != data.document_hash(compute_type):
            errors.append(f"{provider}: document hash for {compute_type} v{current} not recorded; run --write")
    return errors


def _record(provider: str, data) -> None:
    path = data.POLICY_PATH
    raw = json.loads(path.read_text())
    current = str(raw["version"])
    recorded = raw["version_hashes"].get(current)
    if recorded is not None and recorded != data.content_hash():
        raise DriftError(
            f"{provider}: version {current} is released with different grants. "
            f'Bump "version" to {int(current) + 1} instead of editing a released version.'
        )
    raw["version_hashes"][current] = data.content_hash()
    for compute_type in data.COMPUTE_TYPES:
        raw["document_hashes"].setdefault(compute_type, {})[current] = data.document_hash(compute_type)
    path.write_text(json.dumps(raw, indent=2) + "\n")
    data.load.cache_clear()


def _render() -> dict[Path, str]:
    out: dict[Path, str] = {}
    for path, comment, name, provider, body_fn in targets():
        text = out.get(path) or path.read_text()
        out[path] = _replace_region(text, comment, name, provider, body_fn(), path)
    return out


def run(write: bool) -> int:
    modules = {provider: _load_policy_data(provider) for provider in PROVIDERS}
    try:
        if write:
            for provider, data in modules.items():
                _record(provider, data)
        errors = [e for provider, data in modules.items() for e in _check_versions(provider, data)]
        rendered = _render()
    except DriftError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for path, text in rendered.items():
        if path.read_text() != text:
            if write:
                path.write_text(text)
            else:
                errors.append(f"{path.relative_to(REPO_ROOT)}: generated region drifted; run --write")
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        print(f"Run: python {Path(__file__).relative_to(REPO_ROOT)} --write", file=sys.stderr)
        return 1
    versions = ", ".join(f"{p} v{m.current_version()}" for p, m in modules.items())
    print(f"Cloud policies ({versions}): all generated regions are up to date.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="fail if a version or generated region drifted")
    group.add_argument("--write", action="store_true", help="record hashes and regenerate regions")
    args = parser.parse_args(argv)
    return run(write=args.write)


if __name__ == "__main__":
    sys.exit(main())
