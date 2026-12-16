"""Version gate and generated regions for the non-AWS onboarding policies.

    python .../cloud_providers/cloud_policy_generate.py --check   # CI gate
    python .../cloud_providers/cloud_policy_generate.py --write   # after editing a policy.json

Generic over providers: every folder next to this file that holds policy.json, policy_data.py
and render.py is a provider (AWS keeps its own generator in aws/iam_policy/). The provider's
onboarding script and compute types come from the platform catalog (shared/cloud_catalog.py),
so a policy whose compute types drift from the catalog fails here. Each released version is
bound to a hash of its effective grants; changing a grant without bumping "version" fails.
Regions between BEGIN GENERATED / END GENERATED markers in the onboarding scripts, the
onboarding docs and the frontend /security summary are rendered from the data and must not be
hand-edited. Stdlib only, no Django: CI runs this without a settings module.
"""

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]
CATALOG_PATH = REPO_ROOT / "deployment-services" / "shared" / "cloud_catalog.py"
FRONTEND_SUMMARY = Path("launchpad-frontend/lib/cloud-policy-summary.ts")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def discover_providers() -> tuple[str, ...]:
    return tuple(sorted(d.name for d in HERE.iterdir() if (d / "render.py").is_file()))


PROVIDERS = discover_providers()


def _provider_modules(provider: str):
    data = _load(f"_{provider}_policy_data", HERE / provider / "policy_data.py")
    render = _load(f"_{provider}_render", HERE / provider / "render.py")
    return data, render


def _catalog():
    return _load("_launchpad_cloud_catalog", CATALOG_PATH)


def _helpers():
    return _load("_launchpad_policy_render", Path(__file__).resolve().parent / "policy_render.py")


def _source_hint(provider: str) -> str:
    return f"deployment-services/infrastructure-service/api/cloud_providers/{provider}/policy.json"


def _markers(comment: str, name: str, provider: str) -> tuple[str, str]:
    hint = _source_hint(provider)
    if comment == "<!--":
        return (f"<!-- BEGIN GENERATED: {name} — source: {hint} -->", "<!-- END GENERATED -->")
    return (f"{comment} BEGIN GENERATED: {name} — source: {hint}", f"{comment} END GENERATED")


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


def _compute_labels(catalog) -> dict[str, str]:
    return {c.id: c.label for p in catalog.PROVIDERS.values() for c in p.compute}


def targets() -> list[tuple[Path, str, str, str, callable]]:
    catalog = _catalog()
    helpers = _helpers()
    labels = _compute_labels(catalog)
    out = []
    summaries = []
    for provider in PROVIDERS:
        data, render = _provider_modules(provider)
        script = Path("app_scripts") / catalog.PROVIDERS[provider].onboarding_script
        out.append((script, "#", f"{provider}-policy", provider,
                    lambda d=data, r=render: r.script_region(d, helpers)))
        out.append((render.DOC, "<!--", f"{provider}-permissions", provider,
                    lambda d=data, r=render: r.doc_region(d, helpers, labels)))
        summaries.append((provider, data, render))

    def frontend_region() -> str:
        return "\n\n".join(
            f"export const {provider.upper()}_POLICY = {helpers.ts_value(render.summary(data, helpers))} as const;"
            for provider, data, render in summaries
        )

    out.append((FRONTEND_SUMMARY, "//", "cloud-policy-summary", "{" + ",".join(PROVIDERS) + "}", frontend_region))
    return [(REPO_ROOT / path, comment, name, provider, fn) for path, comment, name, provider, fn in out]


def _check_catalog(provider: str, data) -> list[str]:
    entry = _catalog().PROVIDERS.get(provider)
    if entry is None:
        return [f"{provider}: no such provider in shared/cloud_catalog.py"]
    if tuple(sorted(entry.compute_ids())) != tuple(sorted(data.COMPUTE_TYPES)):
        return [(f"{provider}: policy compute types {sorted(data.COMPUTE_TYPES)} differ from the catalog's "
                 f"{sorted(entry.compute_ids())}; every catalog compute type needs grants")]
    return []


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


SHELL_UNSAFE = ("$", "`")
_ASSIGNMENT = re.compile(r'^[A-Z][A-Z0-9_]*="(.*)"$')


def _strings(value, path: str):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key, f"{path} (key)")
            yield from _strings(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _strings(item, f"{path}[{index}]")


def _check_shell_safe(provider: str, data) -> list[str]:
    """Policy strings reach the onboarding scripts as double-quoted assignments and heredocs.
    Refuse what bash would expand there, the way the AWS generator's _assert_invariants does."""
    return [
        f"{provider}: policy.json{path} contains {char!r}, which is unsafe to embed in a shell script"
        for path, text in _strings(data.load(), "")
        for char in SHELL_UNSAFE
        if char in text
    ]


def _check_script_region(path: Path, name: str, body: str) -> list[str]:
    errors = []
    for line in body.splitlines():
        match = _ASSIGNMENT.match(line)
        if match and any(char in match.group(1) for char in (*SHELL_UNSAFE, '"', "\\")):
            errors.append(f"{path.name} region {name}: unsafe character in shell assignment {line!r}")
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
    errors: list[str] = []
    for path, comment, name, provider, body_fn in targets():
        text = out.get(path) or path.read_text()
        body = body_fn()
        if comment == "#":
            errors += _check_script_region(path, name, body)
        out[path] = _replace_region(text, comment, name, provider, body, path)
    if errors:
        raise DriftError("; ".join(errors))
    return out


def run(write: bool) -> int:
    modules = {provider: _provider_modules(provider)[0] for provider in PROVIDERS}
    unsafe = [e for provider, data in modules.items() for e in _check_shell_safe(provider, data)]
    if unsafe:
        for error in unsafe:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    try:
        if write:
            for provider, data in modules.items():
                _record(provider, data)
        errors = [e for provider, data in modules.items() for e in _check_catalog(provider, data)]
        errors += [e for provider, data in modules.items() for e in _check_versions(provider, data)]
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
