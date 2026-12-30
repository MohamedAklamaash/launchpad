"""What a source tree is, decided from its file names and a few small files, before any build is
spent. Pure: callers pass the file names and a reader, so the same rules run on a fetched tarball
(the build path) and on a provider's file tree (the new-application wizard).

A tree is one of: a Dockerfile build, a Node server, a Node front-end static site, a plain HTML
site, another supported language, or something Launchpad cannot build (`deployable` False, with
the exact fix in `fix`). Static sites build with the Paketo Node build and are served by the
Paketo web-servers (nginx) buildpack, which is part of the pinned builder.
"""
import dataclasses
from collections.abc import Callable, Iterable

from shared.buildpacks import SUPPORTED_STACKS, buildpacks_enabled

from api.build_commands import NO_COMMANDS, BuildCommands
from api.builds.preflight_commands import finish
from api.builds.preflight_node import classify_node, package_json
from api.builds.preflight_python import classify_python, python_project_manager
from api.builds.preflight_result import (
    KIND_DOCKERFILE,
    KIND_HTML_STATIC,
    KIND_UNKNOWN,
    STATIC_BUILDPACK_ORDER,
    STATIC_DEFAULT_PORT,
    Preflight,
    refuse,
)

__all__ = [
    "Preflight", "classify", "dockerfile_preflight", "missing_dockerfile", "monorepo_hint", "preflight_summary",
]

HTML_ROOT = "."
NO_STACK_SUMMARY = "No supported language found in the repository for a build without a Dockerfile."


def _classify_html(files: set[str]) -> Preflight | None:
    if "index.html" not in files:
        return None
    return Preflight(
        KIND_HTML_STATIC, "Static site (HTML)",
        "This is a plain HTML site. Launchpad will serve it with nginx on the port below (8080 by default).",
        pack_env=(("BP_WEB_SERVER", "nginx"), ("BP_WEB_SERVER_ROOT", HTML_ROOT)),
        buildpack_order=STATIC_BUILDPACK_ORDER, port=STATIC_DEFAULT_PORT,
    )


def _php() -> Preflight:
    return refuse(
        KIND_UNKNOWN, "PHP project",
        "This looks like a PHP project, and the buildpack builder Launchpad uses has no PHP support.",
        "Add a Dockerfile (for example from the php:apache image).",
    )


def _unknown() -> Preflight:
    markers = ", ".join(marker for stack in SUPPORTED_STACKS for marker in stack.markers)
    return refuse(
        KIND_UNKNOWN, "Unknown project type", NO_STACK_SUMMARY,
        f"Add a Dockerfile, or add one of: {markers}, or an index.html for a static site.",
    )


def _classify_stack(names: set[str], package: dict | None, tree: set[str], read: Callable[[str], str | None]) -> Preflight:
    if package is not None:
        return classify_node(package, names, read)
    if "composer.json" in names:
        return _php()
    if refused := python_project_manager(names):
        return refused
    if "requirements.txt" in names:
        return classify_python(names, tree, read)
    for stack in SUPPORTED_STACKS:
        if names.intersection(stack.markers):
            return Preflight(stack.id, stack.label, f"Launchpad will build it with the {stack.label} buildpack.")
    return _classify_html(names) or _unknown()


def classify(files: Iterable[str], read: Callable[[str], str | None], tree: Iterable[str] | None = None,
             commands: BuildCommands = NO_COMMANDS, mode_of: Callable[[str], int | None] | None = None) -> Preflight:
    """`files` are the names at the build context root; `read(name)` returns one of them as text;
    `tree` is every path under the context (defaults to `files`) for the checks that look deeper;
    `commands` are the application's install, build and start commands and `mode_of(path)` a file's
    mode when it is known (api/builds/preflight_commands.py)."""
    names = set(files)
    paths = set(tree) if tree is not None else names
    package = package_json(names, read)
    result = _classify_stack(names, package, paths, read)
    return finish(result, commands, names, paths, package, mode_of)


def dockerfile_preflight(path: str) -> Preflight:
    return Preflight(KIND_DOCKERFILE, "Dockerfile", f"Launchpad will build the Dockerfile at {path}.")


def missing_dockerfile(path: str, fix: str) -> Preflight:
    return refuse(KIND_UNKNOWN, "No Dockerfile", f"No Dockerfile was found at {path}.", fix)


def _subdirectory_projects(paths: list[str]) -> list[str]:
    markers = {marker for stack in SUPPORTED_STACKS for marker in stack.markers} | {"index.html"}
    found = {p.rsplit("/", 1)[0] for p in paths if p.count("/") == 1 and p.rsplit("/", 1)[1] in markers}
    return sorted(found)


def monorepo_hint(paths: list[str], read_file: Callable[[str], str | None]) -> Preflight | None:
    """The project that sits in one subfolder of a repository whose root holds none: the verdict for
    that folder, carrying the build context to set."""
    for directory in _subdirectory_projects(paths):
        prefix = f"{directory}/"
        inner = [p[len(prefix):] for p in paths if p.startswith(prefix)]
        root = [p for p in inner if "/" not in p]
        found = classify(root, lambda name, prefix=prefix: read_file(prefix + name), inner)
        if found.kind == KIND_UNKNOWN and not found.deployable:
            continue
        summary = f"The project is in the {directory}/ folder, not at the repository root. {found.summary}"
        return dataclasses.replace(
            found, label=f"{found.label} in {directory}/", summary=summary, build_context=directory,
        )
    return None


def preflight_summary(paths: list[str], dockerfiles: list[str],
                      read_file: Callable[[str], str | None]) -> dict | None:
    """What a deploy of this repository would do, for the new-application wizard: None when
    buildpacks are off or a Dockerfile exists, otherwise the source preflight's verdict. A project
    that sits in one subfolder is reported with the build context to set."""
    if not buildpacks_enabled() or dockerfiles:
        return None
    result = classify([p for p in paths if "/" not in p], read_file, paths)
    if result.kind == KIND_UNKNOWN:
        result = monorepo_hint(paths, read_file) or result
    return result.to_dict()
