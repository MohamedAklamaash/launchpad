from api.builds.preflight import classify
from api.fixes.context import FixContext
from api.fixes.generators.docker import (
    dockerignore,
    executable_start_script,
    static_site_dockerfile,
)
from api.fixes.generators.node import node_scripts, node_version_pin
from api.fixes.generators.python import (
    python_procfile,
    python_server_requirement,
    python_version_pin,
)
from api.fixes.model import FixProposal, SourceTree

GENERATORS = (
    node_scripts, node_version_pin, python_server_requirement, python_procfile, python_version_pin,
    static_site_dockerfile, executable_start_script, dockerignore,
)


def propose_all(tree: SourceTree, build_context: str = "", can_set_file_mode: bool = True) -> list[FixProposal]:
    scoped = tree.scoped(build_context)
    preflight = classify(scoped.root_files, scoped.read, set(scoped.paths))
    ctx = FixContext(scoped, preflight)
    proposals = (generate(ctx) for generate in GENERATORS)
    return [p.under(build_context) for p in proposals if p is not None and (can_set_file_mode or not p.needs_file_mode)]
