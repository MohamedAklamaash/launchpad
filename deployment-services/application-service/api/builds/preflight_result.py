"""The verdict of the source preflight (api/builds/preflight.py): what a source tree is, what
Launchpad will do with it, or why it cannot and the exact fix."""
from dataclasses import dataclass

KIND_DOCKERFILE = "dockerfile"
KIND_NODE_SERVER = "node_server"
KIND_NODE_STATIC = "node_static"
KIND_HTML_STATIC = "html_static"
KIND_PYTHON = "python"
KIND_NODE_UNRUNNABLE = "node_unrunnable"
KIND_UNKNOWN = "unknown"

# The environment-variables buildpack must run before the web server's launch-time setup, or the
# default PORT it bakes in is applied too late and nginx listens on 8080.
STATIC_BUILDPACK_ORDER = ("paketo-buildpacks/environment-variables", "paketo-buildpacks/web-servers")
STATIC_DEFAULT_PORT = 8080


@dataclass(frozen=True)
class Preflight:
    kind: str
    label: str
    summary: str
    deployable: bool = True
    fix: str = ""
    pack_env: tuple[tuple[str, str], ...] = ()
    buildpack_order: tuple[str, ...] = ()
    procfile: str = ""
    placeholder_entry: str = ""
    port: int | None = None
    build_context: str = ""
    fixable_by: str = ""
    warnings: tuple[str, ...] = ()
    default_commands: tuple[str, str, str] = ("", "", "")
    overridable: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        install, build, start = self.default_commands
        return {"kind": self.kind, "label": self.label, "summary": self.summary, "deployable": self.deployable,
                "fix": self.fix, "port": self.port, "build_context": self.build_context,
                "fixable_by": self.fixable_by, "warnings": list(self.warnings),
                "commands": {"install": install, "build": build, "start": start},
                "overridable": list(self.overridable)}

    def refusal(self) -> str:
        return f"{self.summary} {self.fix}".strip()


def refuse(kind: str, label: str, summary: str, fix: str, fixable_by: str = "") -> Preflight:
    return Preflight(kind, label, summary, deployable=False, fix=fix, fixable_by=fixable_by)
