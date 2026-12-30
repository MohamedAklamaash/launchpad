"""Node.js fixes: a start script in package.json, and a runtime version the builder has."""
import json
import re

from shared.buildpacks import NODE_VERSIONS

from api.builds.preflight_node import SERVER_ENTRY_FILES, STATIC_FRAMEWORKS
from api.builds.preflight_result import KIND_NODE_STATIC, KIND_NODE_UNRUNNABLE
from api.builds.versions import satisfiable
from api.fixes.context import FixContext
from api.fixes.json_edit import parse_stable, set_in_section
from api.fixes.model import MODE_FILE, FixProposal

PREFERRED_NODE_LINE = "22"
_SAFE_ENTRY = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*\.(js|cjs|mjs)$")
_FRONT_END_PACKAGES = {framework.package for framework in STATIC_FRAMEWORKS} | {"@angular/cli"}


def _section(package: dict, key: str) -> dict:
    value = package.get(key)
    return value if isinstance(value, dict) else {}


def _entry_file(package: dict, ctx: FixContext) -> str | None:
    main = package.get("main")
    candidates = ([main] if isinstance(main, str) else []) + [n for n in SERVER_ENTRY_FILES]
    for name in candidates:
        if _SAFE_ENTRY.match(name) and ".." not in name.split("/") and name in ctx.tree.paths:
            return name
    return None


def _missing_scripts(package: dict, ctx: FixContext) -> dict[str, str]:
    scripts = _section(package, "scripts")
    deps = set(_section(package, "dependencies")) | set(_section(package, "devDependencies"))
    has_start = isinstance(scripts.get("start"), str) and bool(scripts["start"].strip())
    if "next" in deps:
        if ctx.preflight.kind != KIND_NODE_UNRUNNABLE:
            return {}
        return {k: v for k, v in (("build", "next build"), ("start", "next start")) if k not in scripts}
    if has_start or deps & _FRONT_END_PACKAGES or ctx.preflight.kind == KIND_NODE_STATIC:
        return {}
    entry = _entry_file(package, ctx)
    return {"start": f"node {entry}"} if entry else {}


def node_scripts(ctx: FixContext) -> FixProposal | None:
    if ctx.builds_from_dockerfile:
        return None
    text = ctx.read("package.json")
    parsed = parse_stable(text) if text else None
    if parsed is None:
        return None
    additions = _missing_scripts(parsed[0], ctx)
    updated = set_in_section(text, "scripts", additions) if additions else None
    if updated is None:
        return None
    listing = ", ".join(f'"{k}": "{v}"' for k, v in additions.items())
    return FixProposal(
        "node-start-script", "Add a start script to package.json",
        f"Launchpad runs your app with its start script, and package.json has none. This adds {listing} to \"scripts\" "
        "and leaves the rest of the file as it is.",
        (ctx.replace("package.json", updated, ctx.tree.modes.get("package.json", MODE_FILE)),),
        addresses=("buildpacks_no_start_entry", "buildpacks_no_language"),
        resolves_refusal=not ctx.preflight.deployable,
    )


def _requested_node(package: dict, ctx: FixContext) -> tuple[str, str] | None:
    engines = _section(package, "engines").get("node")
    if isinstance(engines, str) and engines.strip():
        return "package.json", engines.strip()
    for name in (".nvmrc", ".node-version"):
        text = (ctx.read(name) or "").strip()
        if text:
            return name, text.splitlines()[0].strip()
    return None


def node_version_pin(ctx: FixContext) -> FixProposal | None:
    if ctx.builds_from_dockerfile:
        return None
    text = ctx.read("package.json")
    try:
        package = json.loads(text) if text else None
    except ValueError:
        return None
    requested = _requested_node(package, ctx) if isinstance(package, dict) else None
    if requested is None or satisfiable(requested[1], NODE_VERSIONS):
        return None
    source, wanted = requested
    pinned = f"{PREFERRED_NODE_LINE}.x" if source == "package.json" else f"{PREFERRED_NODE_LINE}\n"
    content = set_in_section(text, "engines", {"node": pinned}) if source == "package.json" else pinned
    if content is None:
        return None
    return FixProposal(
        "node-version-pin", f"Pin Node.js to {PREFERRED_NODE_LINE}",
        f"{source} asks for Node.js {wanted}, which the builder does not have. This changes it to {PREFERRED_NODE_LINE}, "
        "a line the builder has.",
        (ctx.replace(source, content, ctx.tree.modes.get(source, MODE_FILE)),),
        addresses=("preflight_refusal", "buildpacks_unavailable"), resolves_refusal=True,
    )
