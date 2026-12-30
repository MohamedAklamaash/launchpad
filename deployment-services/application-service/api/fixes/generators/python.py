"""Python fixes: the server a Flask, FastAPI or Django app starts with, a Procfile, a runtime version."""
import re

from shared.buildpacks import PYTHON_VERSIONS

from api.builds.preflight_python import start_plan
from api.builds.versions import available_lines, satisfiable
from api.fixes.context import FixContext
from api.fixes.model import MODE_FILE, FixFile, FixProposal

PREFERRED_PYTHON_LINE = "3.12"


def _plan(ctx: FixContext):
    if "requirements.txt" not in ctx.files or ctx.builds_from_dockerfile:
        return None
    return start_plan(set(ctx.tree.paths), lambda name: ctx.read(name))


def python_server_requirement(ctx: FixContext) -> FixProposal | None:
    plan = _plan(ctx)
    if plan is None or plan[0] in plan[3]:
        return None
    server, _, framework, _ = plan
    text = ctx.read("requirements.txt") or ""
    updated = text + ("" if text.endswith("\n") or not text else "\n") + f"{server}\n"
    return FixProposal(
        "python-server-requirement", f"Add {server} to requirements.txt",
        f"This is a {framework} app and Launchpad starts it with {server}, which requirements.txt does not list. "
        f"This adds one line, {server}.",
        (ctx.replace("requirements.txt", updated, ctx.tree.modes.get("requirements.txt", MODE_FILE)),),
        addresses=("preflight_refusal", "buildpacks_no_start_entry", "app_crashed_on_start"), resolves_refusal=True,
    )


def python_procfile(ctx: FixContext) -> FixProposal | None:
    plan = _plan(ctx)
    if plan is None or plan[0] not in plan[3] or "Procfile" in ctx.files:
        return None
    command = plan[1]
    return FixProposal(
        "python-procfile", "Add a Procfile that starts the app",
        "Launchpad starts this app with the command below, worked out from your code. A Procfile in the repository makes "
        "it explicit, and you can change the command later.",
        (FixFile("Procfile", MODE_FILE, f"web: {command}\n"),),
        addresses=("buildpacks_no_start_entry", "app_crashed_on_start"),
    )


def _requested_python(ctx: FixContext) -> tuple[str, str] | None:
    if (text := (ctx.read(".python-version") or "").strip()):
        return ".python-version", text.splitlines()[0].strip()
    match = re.match(r"python-(\d[\d.]*)", (ctx.read("runtime.txt") or "").strip())
    return ("runtime.txt", match.group(1)) if match else None


def _pinned_text(source: str) -> str:
    if source == ".python-version":
        return f"{PREFERRED_PYTHON_LINE}\n"
    patch = [v for v in PYTHON_VERSIONS if v.startswith(f"{PREFERRED_PYTHON_LINE}.")][-1]
    return f"python-{patch}\n"


def python_version_pin(ctx: FixContext) -> FixProposal | None:
    if ctx.builds_from_dockerfile:
        return None
    requested = _requested_python(ctx)
    if requested is None or satisfiable(requested[1], PYTHON_VERSIONS):
        return None
    source, wanted = requested
    if not any(v.startswith(f"{PREFERRED_PYTHON_LINE}.") for v in PYTHON_VERSIONS):
        return None
    return FixProposal(
        "python-version-pin", f"Pin Python to {PREFERRED_PYTHON_LINE}",
        f"{source} asks for Python {wanted}, which the builder does not have (it has {available_lines(PYTHON_VERSIONS)}). "
        f"This changes it to {PREFERRED_PYTHON_LINE}.",
        (ctx.replace(source, _pinned_text(source), ctx.tree.modes.get(source, MODE_FILE)),),
        addresses=("preflight_refusal", "buildpacks_unavailable"), resolves_refusal=True,
    )
