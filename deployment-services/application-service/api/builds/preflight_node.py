"""Source preflight for a Node.js project: a server, a Next.js app, or a front-end whose build output
a web server serves. See api/builds/preflight.py for how this is reached."""
import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from shared.buildpacks import NODE_VERSIONS

from api.builds.preflight_result import (
    KIND_NODE_SERVER,
    KIND_NODE_STATIC,
    KIND_NODE_UNRUNNABLE,
    STATIC_BUILDPACK_ORDER,
    STATIC_DEFAULT_PORT,
    Preflight,
    refuse,
)
from api.builds.versions import available_lines, satisfiable

SERVER_ENTRY_FILES = tuple(f"{name}.{ext}" for name in ("server", "app", "main", "index") for ext in ("js", "cjs", "mjs"))
_DEV_SERVER_START = re.compile(
    r"\b(react-scripts\s+start|vite(\s+(dev|serve|preview))?|gatsby\s+develop|astro\s+(dev|preview)|"
    r"vue-cli-service\s+serve|ng\s+serve|parcel(\s+serve)?|svelte-kit\s+dev)\s*$",
    re.IGNORECASE,
)
_NEXT_EXPORT = re.compile(r"""output\s*:\s*['"]export['"]""")
_NEXT_CONFIGS = ("next.config.js", "next.config.mjs", "next.config.cjs", "next.config.ts")
_SAFE_DIR = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*$")
_VITE_CONFIGS = tuple(f"vite.config.{ext}" for ext in ("js", "ts", "mjs", "mts", "cjs"))
_ASTRO_CONFIGS = tuple(f"astro.config.{ext}" for ext in ("js", "ts", "mjs", "mts"))
_CRA_ENV_FILES = (".env", ".env.production")
_ANGULAR = "@angular/cli"


def _key_re(key: str) -> tuple[re.Pattern, re.Pattern]:
    literal = re.compile(rf"""\b{key}\s*:\s*(['"`])([^'"`]*)\1""")
    return literal, re.compile(rf"\b{key}\b")


@dataclass(frozen=True)
class StaticFramework:
    package: str
    label: str
    default_dir: str
    single_page: bool
    config_files: tuple[str, ...] = ()
    config_key: str = ""
    build_path_env: bool = False


STATIC_FRAMEWORKS = (
    StaticFramework("react-scripts", "Create React App", "build", True, build_path_env=True),
    StaticFramework("@vue/cli-service", "Vue CLI", "dist", True, ("vue.config.js", "vue.config.cjs"), "outputDir"),
    StaticFramework("gatsby", "Gatsby", "public", False),
    StaticFramework("astro", "Astro", "dist", False, _ASTRO_CONFIGS, "outDir"),
    StaticFramework("@sveltejs/adapter-static", "SvelteKit (static adapter)", "build", False,
                    ("svelte.config.js",), "pages"),
    StaticFramework("vite", "Vite", "dist", True, _VITE_CONFIGS, "outDir"),
    StaticFramework("parcel", "Parcel", "dist", True),
)
_NEXT = StaticFramework("next", "Next.js (static export)", "out", False)


def package_json(files: set[str], read: Callable[[str], str | None]) -> dict | None:
    if "package.json" not in files:
        return None
    try:
        data = json.loads(read("package.json") or "")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _section(package: dict, key: str) -> dict:
    value = package.get(key)
    return value if isinstance(value, dict) else {}


def _dependencies(package: dict) -> set[str]:
    return set(_section(package, "dependencies")) | set(_section(package, "devDependencies"))


def _has_server(files: set[str], scripts: dict) -> bool:
    start = scripts.get("start")
    if isinstance(start, str) and start.strip() and not _DEV_SERVER_START.search(start.strip()):
        return True
    return any(name in files for name in SERVER_ENTRY_FILES)


_HTTP_SERVER = re.compile(
    r"""\.listen\(|createServer\(|from ['"](express|fastify|koa)['"]|require\(['"](express|fastify|koa|http)['"]\)"""
)


def _front_end_has_server(files: set[str], scripts: dict, read: Callable[[str], str | None]) -> bool:
    """For a project with a front-end framework: a real start script, or a root file that serves HTTP.
    A bundler entry such as main.js or index.js does not make it a server."""
    start = scripts.get("start")
    if isinstance(start, str) and start.strip() and not _DEV_SERVER_START.search(start.strip()):
        return True
    return any(_HTTP_SERVER.search(read(name) or "") for name in SERVER_ENTRY_FILES if name in files)


def _next_exports(files: set[str], read: Callable[[str], str | None]) -> bool:
    return any(_NEXT_EXPORT.search(read(name) or "") for name in _NEXT_CONFIGS if name in files)


def _static_framework(deps: set[str], files: set[str], read: Callable[[str], str | None]) -> StaticFramework | None:
    if "next" in deps and _next_exports(files, read):
        return _NEXT
    return next((f for f in STATIC_FRAMEWORKS if f.package in deps), None)


def _clean_dir(raw: str) -> str | None:
    value = raw.strip().strip("'\"")
    value = value.removeprefix("./")
    value = value.rstrip("/")
    return value if _SAFE_DIR.match(value) and ".." not in value.split("/") else None


def _declared_dir(framework: StaticFramework, files: set[str], read: Callable[[str], str | None], scripts: dict):
    """The output folder the project declares: (folder, None), (None, None) when it declares none,
    or (None, 'why') when it declares one that cannot be read as a plain folder name."""
    if framework.build_path_env:
        texts = [read(n) or "" for n in _CRA_ENV_FILES if n in files] + [str(scripts.get("build", ""))]
        for text in texts:
            match = re.search(r"\bBUILD_PATH\s*=\s*(\S+)", text)
            if match:
                folder = _clean_dir(match.group(1))
                return (folder, None) if folder else (None, f"BUILD_PATH is {match.group(1)}")
    if framework.config_key:
        literal, present = _key_re(framework.config_key)
        for name in (n for n in framework.config_files if n in files):
            text = read(name) or ""
            match = literal.search(text)
            if match:
                folder = _clean_dir(match.group(2))
                return (folder, None) if folder else (None, f"{framework.config_key} is '{match.group(2)}'")
            if present.search(text):
                return None, f"{framework.config_key} in {name} is not a plain folder name"
    return None, None


def _static_env(output_dir: str, single_page: bool) -> tuple[tuple[str, str], ...]:
    env = [("BP_NODE_RUN_SCRIPTS", "build"), ("BP_WEB_SERVER", "nginx"), ("BP_WEB_SERVER_ROOT", output_dir)]
    if single_page:
        env.append(("BP_WEB_SERVER_ENABLE_PUSH_STATE", "true"))
    return tuple(env)


def _node_static(framework: StaticFramework, files: set[str], read: Callable[[str], str | None], scripts: dict) -> Preflight:
    declared, problem = _declared_dir(framework, files, read, scripts)
    if problem:
        return refuse(
            KIND_NODE_UNRUNNABLE, f"{framework.label} with a custom output folder",
            f"Launchpad cannot tell which folder the {framework.label} build writes ({problem}).",
            f"Use a plain folder name such as {framework.default_dir} for the output, or add a Dockerfile.",
        )
    output = declared or framework.default_dir
    return Preflight(
        KIND_NODE_STATIC, f"Static site ({framework.label})",
        f"This is a {framework.label} front-end with no server. Launchpad will run its build script "
        f"and serve the {output}/ folder with nginx on the port below (8080 by default).",
        pack_env=_static_env(output, framework.single_page), buildpack_order=STATIC_BUILDPACK_ORDER,
        port=STATIC_DEFAULT_PORT,
    )


def _requested_node_version(package: dict, files: set[str], read: Callable[[str], str | None]) -> str | None:
    engines = _section(package, "engines").get("node")
    if isinstance(engines, str) and engines.strip():
        return engines.strip()
    for name in (".nvmrc", ".node-version"):
        if name in files and (text := (read(name) or "").strip()):
            return text.splitlines()[0].strip()
    return None


def _unsupported_version(package: dict, files: set[str], read: Callable[[str], str | None]) -> Preflight | None:
    requested = _requested_node_version(package, files, read)
    if requested is None or satisfiable(requested, NODE_VERSIONS):
        return None
    return refuse(
        KIND_NODE_UNRUNNABLE, f"Node.js {requested}",
        f"This project asks for Node.js {requested}, which the buildpack builder does not have.",
        f"The builder has Node.js {available_lines(NODE_VERSIONS)}. Change engines.node (or .nvmrc), or add a Dockerfile.",
    )


def _next_server(scripts: dict) -> Preflight:
    if "build" in scripts and isinstance(scripts.get("start"), str):
        return Preflight(
            KIND_NODE_SERVER, "Next.js server",
            "This is a Next.js app. Launchpad will run its build script, then its start script.",
            pack_env=(("BP_NODE_RUN_SCRIPTS", "build"), ("NODE_ENV", "production")),
        )
    return refuse(
        KIND_NODE_UNRUNNABLE, "Next.js without a start script",
        "This Next.js app has no \"build\" and \"start\" scripts and does not export a static site.",
        "Add \"build\": \"next build\" and \"start\": \"next start\" to package.json, set output: 'export' in "
        "next.config for a static site, set a Start command in Advanced settings, or add a Dockerfile.",
        fixable_by="start_command",
    )


def _unrunnable() -> Preflight:
    return refuse(
        KIND_NODE_UNRUNNABLE, "Node.js project without a server",
        "This Node.js project has no start script and no server file (server.js, app.js, main.js or index.js).",
        "Add a \"start\" script to package.json that starts your server, set a Start command in Advanced settings "
        "(for example node server.js), or add a Dockerfile.",
        fixable_by="start_command",
    )


def _angular() -> Preflight:
    return refuse(
        KIND_NODE_UNRUNNABLE, "Angular front-end",
        "This is an Angular front-end with no server, and Launchpad cannot tell which folder its build writes.",
        "Add a Dockerfile that builds it and serves the output with nginx, set a Start command in Advanced settings, "
        "or add a start script that runs a server.",
        fixable_by="start_command",
    )


def classify_node(package: dict, files: set[str], read: Callable[[str], str | None]) -> Preflight:
    if (refused := _unsupported_version(package, files, read)) is not None:
        return refused
    deps = _dependencies(package)
    scripts = _section(package, "scripts")
    framework = _static_framework(deps, files, read)
    if framework is not None and "build" in scripts and (framework is _NEXT or not _front_end_has_server(files, scripts, read)):
        return _node_static(framework, files, read, scripts)
    if "next" in deps:
        return _next_server(scripts)
    if _has_server(files, scripts):
        return Preflight(KIND_NODE_SERVER, "Node.js",
                         "Launchpad will build it with the Node.js buildpack and run its start script.")
    return _angular() if _ANGULAR in deps else _unrunnable()
