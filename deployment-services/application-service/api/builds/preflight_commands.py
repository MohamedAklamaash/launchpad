"""What the application's install, build and start commands mean for a buildpacks build, decided
from the source tree before anything is built (api/builds/preflight.py calls `finish`).

- Start command: the `web` entry of a Procfile that Launchpad writes into the build input. A
  repository that already has a Procfile is refused when the app also sets a start command: the
  two cannot both be right and Launchpad will not pick one silently.
- Build command (Node.js): `npm run <script>`, `yarn <script>` or `pnpm run <script>` where the script
  is in package.json; it becomes the Node buildpack's BP_NODE_RUN_SCRIPTS. Anything else is refused.
- Install command (Node.js): the Node buildpack installs by itself (npm ci with a package-lock.json,
  yarn install with a yarn.lock, npm install otherwise). The command is accepted only when it is that
  one, so nothing is ignored silently.
- Every other stack installs and builds on its own: an install or build command is refused.
"""
import dataclasses
import re
import shlex
from collections.abc import Callable

from api.build_commands import START, BuildCommands
from api.builds.preflight_node import SERVER_ENTRY_FILES
from api.builds.preflight_result import (
    KIND_HTML_STATIC,
    KIND_NODE_SERVER,
    KIND_NODE_STATIC,
    KIND_NODE_UNRUNNABLE,
    KIND_PYTHON,
    Preflight,
    refuse,
)

NODE_KINDS = (KIND_NODE_SERVER, KIND_NODE_STATIC, KIND_NODE_UNRUNNABLE)
SCRIPT_RUN = re.compile(r"^(?:npm run(?:-script)?|yarn(?: run)?|pnpm(?: run)?)\s+([A-Za-z0-9:_.-]+)$")
INSTALLERS = {
    "package-lock.json": ("npm ci",),
    "yarn.lock": ("yarn install", "yarn", "yarn install --frozen-lockfile", "yarn install --immutable"),
    "": ("npm install", "npm i"),
}
DEFAULT_INSTALL = {"package-lock.json": "npm ci", "yarn.lock": "yarn install", "": "npm install"}
PLAIN_LABELS = {KIND_PYTHON: "Python"}
PLACEHOLDER_CANDIDATES = ("server.js", "app.js", "main.js", "index.js")


def _lockfile(names: set[str]) -> str:
    return next((name for name in ("package-lock.json", "yarn.lock") if name in names), "")


def _scripts(package: dict | None) -> dict:
    value = (package or {}).get("scripts")
    return value if isinstance(value, dict) else {}


def _default_start(result: Preflight, names: set[str], package: dict | None) -> str:
    if "Procfile" in names:
        return "Procfile"
    if result.procfile:
        return result.procfile
    scripts = _scripts(package)
    if result.kind == KIND_NODE_SERVER and isinstance(scripts.get("start"), str):
        return "npm start"
    entry = next((n for n in SERVER_ENTRY_FILES if n in names), "")
    return f"node {entry}" if result.kind == KIND_NODE_SERVER and entry else ""


def with_defaults(result: Preflight, names: set[str], package: dict | None) -> Preflight:
    """The commands a build of this tree runs without any setting, and which settings it honours."""
    if result.kind in NODE_KINDS:
        runs_build = result.kind == KIND_NODE_STATIC or ("BP_NODE_RUN_SCRIPTS", "build") in result.pack_env
        build = "npm run build" if runs_build else ""
        defaults = (DEFAULT_INSTALL[_lockfile(names)], build, _default_start(result, names, package))
        return dataclasses.replace(result, default_commands=defaults, overridable=("install", "build", "start"))
    if result.kind == KIND_HTML_STATIC or result.kind == "unknown":
        return result
    return dataclasses.replace(result, default_commands=("", "", _default_start(result, names, package)), overridable=("start",))


def _procfile_conflict(label: str) -> Preflight:
    return refuse(
        "procfile_conflict", f"{label}: Procfile and Start command",
        "The repository has a Procfile, and the application also sets a Start command. Launchpad cannot tell which one should start the app.",
        "Clear the Start command in Advanced settings to use the Procfile, or remove the Procfile from the repository to use the Start command.",
    )


def _stack_without_build_steps(result: Preflight, commands: BuildCommands) -> Preflight | None:
    if result.kind in NODE_KINDS or not commands.any_build_step:
        return None
    which = "Install command" if commands.install else "Build command"
    field = "install" if commands.install else "build"
    return refuse(
        result.kind, f"{result.label}: {which}",
        f"The {result.label} buildpack installs and builds on its own, so Launchpad cannot run a custom {field} command for it.",
        f"Clear the {which} in Advanced settings, or add a Dockerfile that runs your own steps.",
    )


def _script_name(command: str, scripts: dict, label: str) -> tuple[str | None, Preflight | None]:
    match = SCRIPT_RUN.match(command)
    if not match:
        return None, refuse(
            KIND_NODE_UNRUNNABLE, f"{label}: Build command",
            f"Launchpad runs the build of a Node.js project as a package.json script, so it cannot run \"{command}\" as typed.",
            "Put the command in a package.json script, for example \"build\": \"<your command>\", and set the Build command to npm run build. Or add a Dockerfile.",
        )
    name = match.group(1)
    if name not in scripts:
        known = ", ".join(sorted(scripts)) or "none"
        return None, refuse(
            KIND_NODE_UNRUNNABLE, f"{label}: Build command",
            f"The Build command runs the script \"{name}\", but package.json has no script with that name (it has: {known}).",
            f"Add \"{name}\" to the scripts in package.json, or change the Build command to one of the scripts above.",
        )
    return name, None


def _install_problem(command: str, names: set[str], label: str) -> Preflight | None:
    lock = _lockfile(names)
    if command in INSTALLERS[lock]:
        return None
    expected = DEFAULT_INSTALL[lock]
    why = f"the repository has {lock}" if lock else "the repository has no lock file"
    return refuse(
        KIND_NODE_UNRUNNABLE, f"{label}: Install command",
        f"The Node.js buildpack installs dependencies itself, and because {why} it runs `{expected}`. It cannot run \"{command}\" instead.",
        f"Set the Install command to `{expected}` or clear it, or add a Dockerfile to run your own install step.",
    )


def _script_file(argv: list[str]) -> tuple[str, bool] | None:
    """(path in the repository, must be executable) when the command runs a script file."""
    if argv[0].startswith("./") and len(argv[0]) > 2:
        return argv[0][2:], True
    if argv[0] in ("sh", "bash") and len(argv) > 1 and not argv[1].startswith("-"):
        return argv[1].removeprefix("./"), False
    return None


def _script_notes(start: str, tree: set[str], mode_of: Callable[[str], int | None] | None) -> tuple[Preflight | None, tuple[str, ...]]:
    found = _script_file(shlex.split(start))
    if found is None:
        return None, ()
    path, needs_exec = found
    if path not in tree:
        return refuse(
            "start_script_missing", "Start command: script not found",
            f"The Start command runs {path}, but the repository has no file at {path} (relative to the build context).",
            f"Add {path} to the repository, or change the Start command.",
        ), ()
    mode = mode_of(path) if mode_of else None
    if needs_exec and mode is not None and not mode & 0o111:
        note = (
            f"{path} is not marked executable, so ./{path} will fail with \"permission denied\" when the app starts. "
            f"Run `git update-index --chmod=+x {path}` (or chmod +x {path} before committing), push, and deploy again."
        )
        return None, (note,)
    return None, ()


def _placeholder_name(start: str) -> str:
    """A server file name the start command does not mention, so a command that names a missing file still fails."""
    return next((n for n in PLACEHOLDER_CANDIDATES if n not in start), PLACEHOLDER_CANDIDATES[0])


def _starts_by_itself(names: set[str], scripts: dict) -> bool:
    """Whether the Node.js buildpack finds something to start without help: a start script or a server file."""
    start = scripts.get("start")
    return (isinstance(start, str) and bool(start.strip())) or any(n in names for n in SERVER_ENTRY_FILES)


def _node_result(result: Preflight, commands: BuildCommands, names: set[str], package: dict | None) -> Preflight:
    scripts = _scripts(package)
    env = dict(result.pack_env)
    if result.kind == KIND_NODE_STATIC:
        env = {k: v for k, v in env.items() if k == "BP_NODE_RUN_SCRIPTS"} if commands.start else env
    if commands.build:
        name, problem = _script_name(commands.build, scripts, result.label)
        if problem:
            return problem
        env["BP_NODE_RUN_SCRIPTS"] = name
    if commands.start:
        return dataclasses.replace(
            result, kind=KIND_NODE_SERVER, label="Node.js", deployable=True, fix="", fixable_by="", port=None,
            summary="Launchpad will build it with the Node.js buildpack and run your Start command.",
            pack_env=tuple(env.items()), buildpack_order=(), procfile=commands.start,
            placeholder_entry="" if _starts_by_itself(names, scripts) else _placeholder_name(commands.start),
        )
    return dataclasses.replace(result, pack_env=tuple(env.items()))


def apply_commands(result: Preflight, commands: BuildCommands, names: set[str], tree: set[str],
                   package: dict | None, mode_of: Callable[[str], int | None] | None = None) -> Preflight:
    if not result.deployable and not (commands.start and result.fixable_by == START):
        return result
    if commands.start and "Procfile" in names:
        return _procfile_conflict(result.label)
    if (problem := _stack_without_build_steps(result, commands)) is not None:
        return problem
    if result.kind in NODE_KINDS:
        if commands.install and (problem := _install_problem(commands.install, names, result.label)):
            return problem
        result = _node_result(result, commands, names, package)
        if not result.deployable:
            return result
    if not commands.start:
        return result
    if result.kind == KIND_HTML_STATIC:
        return refuse(
            result.kind, "Start command on a plain HTML site",
            "This repository is a plain HTML site, which has no process to start, so a Start command has nothing to run.",
            "Clear the Start command in Advanced settings, or add a package.json and a server.",
        )
    problem, warnings = _script_notes(commands.start, tree, mode_of)
    if problem is not None:
        return problem
    if result.kind in NODE_KINDS:
        return dataclasses.replace(result, warnings=warnings)
    label = result.label if result.deployable else PLAIN_LABELS.get(result.kind, result.label)
    return dataclasses.replace(
        result, label=label, deployable=True, fix="", fixable_by="", procfile=commands.start, warnings=warnings,
        summary=f"Launchpad will build it with the {label} buildpack and run your Start command.",
    )


def finish(result: Preflight, commands: BuildCommands, names: set[str], tree: set[str],
           package: dict | None, mode_of: Callable[[str], int | None] | None = None) -> Preflight:
    return apply_commands(with_defaults(result, names, package), commands, names, tree, package, mode_of)
