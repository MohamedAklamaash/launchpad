"""What a source tree is, decided from its file names and a few small files, before any build is
spent. Pure: callers pass the root-relative file names and a reader, so the same rules run on a
fetched tarball (the build path) and on a provider's file tree (the new-application wizard).

A tree is one of: a Dockerfile build, a Node server, a Node front-end static site, a plain HTML
site, another supported language, or something Launchpad cannot build (`deployable` False, with
the exact fix in `fix`). Static sites build with the Paketo Node build and are served by the
Paketo web-servers (nginx) buildpack, which is part of the pinned builder.
"""
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from shared.buildpacks import SUPPORTED_STACKS, buildpacks_enabled

KIND_DOCKERFILE = "dockerfile"
KIND_NODE_SERVER = "node_server"
KIND_NODE_STATIC = "node_static"
KIND_HTML_STATIC = "html_static"
KIND_NODE_UNRUNNABLE = "node_unrunnable"
KIND_UNKNOWN = "unknown"

SERVER_ENTRY_FILES = tuple(f"{name}.{ext}" for name in ("server", "app", "main", "index") for ext in ("js", "cjs", "mjs"))
HTML_ROOT = "."
# The environment-variables buildpack must run before the web server's launch-time setup, or the
# default PORT it bakes in is applied too late and nginx listens on 8080.
STATIC_BUILDPACK_ORDER = ("paketo-buildpacks/environment-variables", "paketo-buildpacks/web-servers")
NO_STACK_SUMMARY = "No supported language found in the repository for a build without a Dockerfile."

_DEV_SERVER_START = re.compile(
    r"\b(react-scripts\s+start|vite(\s+(dev|serve|preview))?|gatsby\s+develop|astro\s+(dev|preview)|"
    r"vue-cli-service\s+serve|ng\s+serve|parcel(\s+serve)?|svelte-kit\s+dev)\s*$",
    re.IGNORECASE,
)
_NEXT_EXPORT = re.compile(r"""output\s*:\s*['"]export['"]""")
_NEXT_CONFIGS = ("next.config.js", "next.config.mjs", "next.config.cjs", "next.config.ts")


@dataclass(frozen=True)
class StaticFramework:
    package: str
    label: str
    output_dir: str
    single_page: bool


STATIC_FRAMEWORKS = (
    StaticFramework("react-scripts", "Create React App", "build", True),
    StaticFramework("@vue/cli-service", "Vue CLI", "dist", True),
    StaticFramework("gatsby", "Gatsby", "public", False),
    StaticFramework("astro", "Astro", "dist", False),
    StaticFramework("@sveltejs/adapter-static", "SvelteKit (static adapter)", "build", False),
    StaticFramework("vite", "Vite", "dist", True),
    StaticFramework("parcel", "Parcel", "dist", True),
)
_NEXT = StaticFramework("next", "Next.js (static export)", "out", False)
_ANGULAR = "@angular/cli"


@dataclass(frozen=True)
class Preflight:
    kind: str
    label: str
    summary: str
    deployable: bool = True
    fix: str = ""
    pack_env: tuple[tuple[str, str], ...] = ()
    buildpack_order: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {"kind": self.kind, "label": self.label, "summary": self.summary,
                "deployable": self.deployable, "fix": self.fix}

    def refusal(self) -> str:
        return f"{self.summary} {self.fix}".strip()


def _package_json(files: set[str], read: Callable[[str], str | None]) -> dict | None:
    if "package.json" not in files:
        return None
    try:
        data = json.loads(read("package.json") or "")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _dependencies(package: dict) -> set[str]:
    names: set[str] = set()
    for key in ("dependencies", "devDependencies"):
        section = package.get(key)
        if isinstance(section, dict):
            names.update(section)
    return names


def _scripts(package: dict) -> dict:
    scripts = package.get("scripts")
    return scripts if isinstance(scripts, dict) else {}


def _next_exports(files: set[str], read: Callable[[str], str | None]) -> bool:
    return any(_NEXT_EXPORT.search(read(name) or "") for name in _NEXT_CONFIGS if name in files)


def _static_framework(deps: set[str], files: set[str], read: Callable[[str], str | None]) -> StaticFramework | None:
    if "next" in deps and _next_exports(files, read):
        return _NEXT
    for framework in STATIC_FRAMEWORKS:
        if framework.package in deps:
            return framework
    return None


def _has_server(files: set[str], scripts: dict) -> bool:
    start = scripts.get("start")
    if isinstance(start, str) and start.strip() and not _DEV_SERVER_START.search(start.strip()):
        return True
    return any(name in files for name in SERVER_ENTRY_FILES)


def _static_env(output_dir: str, single_page: bool, run_build: bool) -> tuple[tuple[str, str], ...]:
    env = [("BP_WEB_SERVER", "nginx"), ("BP_WEB_SERVER_ROOT", output_dir)]
    if run_build:
        env.insert(0, ("BP_NODE_RUN_SCRIPTS", "build"))
    if single_page:
        env.append(("BP_WEB_SERVER_ENABLE_PUSH_STATE", "true"))
    return tuple(env)


def _node_static(framework: StaticFramework) -> Preflight:
    return Preflight(
        KIND_NODE_STATIC, f"Static site ({framework.label})",
        f"This is a {framework.label} front-end with no server. Launchpad will run its build script "
        f"and serve the {framework.output_dir}/ folder with nginx.",
        pack_env=_static_env(framework.output_dir, framework.single_page, run_build=True),
        buildpack_order=STATIC_BUILDPACK_ORDER,
    )


def _angular_refusal() -> Preflight:
    return Preflight(
        KIND_NODE_UNRUNNABLE, "Angular front-end",
        "This is an Angular front-end with no server, and Launchpad cannot tell which folder its build writes.",
        deployable=False,
        fix="Add a Dockerfile that builds it and serves the output with nginx, or add a start script that "
            "runs a server.",
    )


def _node_unrunnable() -> Preflight:
    return Preflight(
        KIND_NODE_UNRUNNABLE, "Node.js project without a server",
        "This Node.js project has no start script and no server file (server.js, app.js, main.js or index.js).",
        deployable=False,
        fix="Add a \"start\" script to package.json that starts your server, or add a Dockerfile.",
    )


def _classify_node(package: dict, files: set[str], read: Callable[[str], str | None]) -> Preflight:
    deps = _dependencies(package)
    scripts = _scripts(package)
    framework = _static_framework(deps, files, read)
    buildable_front_end = framework is not None and "build" in scripts
    if buildable_front_end and (framework is _NEXT or not _has_server(files, scripts)):
        return _node_static(framework)
    if _has_server(files, scripts):
        return Preflight(KIND_NODE_SERVER, "Node.js", "Launchpad will build it with the Node.js buildpack and run its start script.")
    if _ANGULAR in deps:
        return _angular_refusal()
    return _node_unrunnable()


def _classify_html(files: set[str]) -> Preflight | None:
    if "index.html" not in files:
        return None
    return Preflight(
        KIND_HTML_STATIC, "Static site (HTML)",
        "This is a plain HTML site. Launchpad will serve it with nginx.",
        pack_env=(("BP_WEB_SERVER", "nginx"), ("BP_WEB_SERVER_ROOT", HTML_ROOT)),
        buildpack_order=STATIC_BUILDPACK_ORDER,
    )


def _unknown() -> Preflight:
    markers = ", ".join(marker for stack in SUPPORTED_STACKS for marker in stack.markers)
    return Preflight(
        KIND_UNKNOWN, "Unknown project type",
        NO_STACK_SUMMARY, deployable=False,
        fix=f"Add a Dockerfile, or add one of: {markers}, or an index.html for a static site.",
    )


def classify(files: Iterable[str], read: Callable[[str], str | None]) -> Preflight:
    """`files` are the names at the build context root; `read(name)` returns one of them as text."""
    names = set(files)
    package = _package_json(names, read)
    if package is not None:
        return _classify_node(package, names, read)
    for stack in SUPPORTED_STACKS:
        if names.intersection(stack.markers):
            return Preflight(stack.id, stack.label, f"Launchpad will build it with the {stack.label} buildpack.")
    return _classify_html(names) or _unknown()


def dockerfile_preflight(path: str) -> Preflight:
    return Preflight(KIND_DOCKERFILE, "Dockerfile", f"Launchpad will build the Dockerfile at {path}.")


def missing_dockerfile(path: str, fix: str) -> Preflight:
    return Preflight(
        KIND_UNKNOWN, "No Dockerfile", f"No Dockerfile was found at {path}.", deployable=False, fix=fix,
    )


def _subdirectory_projects(paths: list[str]) -> list[str]:
    markers = {marker for stack in SUPPORTED_STACKS for marker in stack.markers}
    found = {p.rsplit("/", 1)[0] for p in paths if p.count("/") == 1 and p.rsplit("/", 1)[1] in markers}
    return sorted(found)


def _monorepo_hint(paths: list[str], read_file: Callable[[str], str | None]) -> Preflight | None:
    for directory in _subdirectory_projects(paths):
        prefix = f"{directory}/"
        inner = [p[len(prefix):] for p in paths if p.startswith(prefix) and "/" not in p[len(prefix):]]
        found = classify(inner, lambda name, prefix=prefix: read_file(prefix + name))
        if found.kind != KIND_UNKNOWN:
            return Preflight(
                found.kind, f"{found.label} in {directory}/",
                f"The project is in the {directory}/ folder, not at the repository root.",
                deployable=False, fix=f"Set the build context to {directory} in the advanced settings. {found.summary}",
            )
    return None


def preflight_summary(paths: list[str], dockerfiles: list[str],
                      read_file: Callable[[str], str | None]) -> dict | None:
    """What a deploy of this repository's root would do, for the new-application wizard: None when
    buildpacks are off or a Dockerfile exists, otherwise the source preflight's verdict. A project
    that sits in one subfolder is reported with the build context to set."""
    if not buildpacks_enabled() or dockerfiles:
        return None
    result = classify([p for p in paths if "/" not in p], read_file)
    if result.kind == KIND_UNKNOWN:
        result = _monorepo_hint(paths, read_file) or result
    return result.to_dict()
