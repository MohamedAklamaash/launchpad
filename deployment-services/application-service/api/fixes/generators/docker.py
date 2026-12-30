"""Docker-side fixes: an nginx Dockerfile for a static site, a .dockerignore, and the executable bit
on a script a Procfile or Dockerfile runs."""
import re

from api.builds.preflight_result import KIND_HTML_STATIC, KIND_NODE_STATIC
from api.fixes.context import FixContext
from api.fixes.model import MODE_EXEC, MODE_FILE, FixFile, FixProposal

NODE_IMAGE_LINE = "22"
NGINX_IMAGE = "nginxinc/nginx-unprivileged:1.27-alpine"
SERVED_PORT = 8080
_LOCKFILES = (
    ("package-lock.json", "npm ci", "npm run build"),
    ("yarn.lock", "corepack enable && yarn install --frozen-lockfile", "yarn build"),
    ("pnpm-lock.yaml", "corepack enable && pnpm install --frozen-lockfile", "pnpm run build"),
)
_SCRIPT_CALL = re.compile(r"(?<![\w/.-])\./([A-Za-z0-9_][\w./-]*\.sh)\b")


def _nginx_conf(single_page: bool) -> str:
    fallback = "/index.html" if single_page else "=404"
    return (
        f"server {{\n    listen {SERVED_PORT};\n    root /usr/share/nginx/html;\n    index index.html;\n\n"
        f"    location / {{\n        try_files $uri $uri/ {fallback};\n    }}\n}}\n"
    )


def _install_steps(files: set[str]) -> tuple[str, str, str]:
    for lockfile, install, build in _LOCKFILES:
        if lockfile in files:
            return lockfile, install, build
    return "", "npm install", "npm run build"


def _node_stage(files: set[str], output: str) -> str:
    lockfile, install, build = _install_steps(files)
    manifests = f"package.json {lockfile}".strip()
    return (
        f"FROM node:{NODE_IMAGE_LINE}-alpine AS build\nWORKDIR /app\nCOPY {manifests} ./\nRUN {install}\nCOPY . .\n"
        f"RUN {build}\n\nFROM {NGINX_IMAGE}\nCOPY --from=build /app/{output} /usr/share/nginx/html\n"
    )


def _html_stage() -> str:
    return f"FROM {NGINX_IMAGE}\nCOPY . /usr/share/nginx/html\n"


def static_site_dockerfile(ctx: FixContext) -> FixProposal | None:
    kind = ctx.preflight.kind
    if kind not in (KIND_NODE_STATIC, KIND_HTML_STATIC) or "Dockerfile" in ctx.files or "nginx.conf" in ctx.files:
        return None
    env = dict(ctx.preflight.pack_env)
    stage = _node_stage(ctx.files, env.get("BP_WEB_SERVER_ROOT", "dist")) if kind == KIND_NODE_STATIC else _html_stage()
    dockerfile = f"{stage}COPY nginx.conf /etc/nginx/conf.d/default.conf\nEXPOSE {SERVED_PORT}\n"
    single_page = env.get("BP_WEB_SERVER_ENABLE_PUSH_STATE") == "true"
    return FixProposal(
        "static-site-dockerfile", "Add a Dockerfile that serves the site with nginx",
        f"This adds a Dockerfile and an nginx.conf that serve your site on port {SERVED_PORT}. Launchpad then builds the "
        f"Dockerfile instead of using a buildpack. Set the application's port to {SERVED_PORT}.",
        (FixFile("Dockerfile", MODE_FILE, dockerfile), FixFile("nginx.conf", MODE_FILE, _nginx_conf(single_page))),
        addresses=("dockerfile_missing", "buildpacks_unavailable", "preflight_refusal"),
        resolves_refusal=False,
    )


def _ignored(files: set[str]) -> list[str]:
    lines = [".git", ".github", ".env", ".env.*", "*.log", ".DS_Store"]
    if "package.json" in files:
        lines.append("node_modules")
    if "requirements.txt" in files or any(f.endswith(".py") for f in files):
        lines += ["__pycache__", "*.pyc", ".venv", "venv"]
    return lines


def dockerignore(ctx: FixContext) -> FixProposal | None:
    if ".dockerignore" in ctx.files or "Dockerfile" not in ctx.files:
        return None
    return FixProposal(
        "dockerignore", "Add a .dockerignore",
        "A .dockerignore keeps the git history, local dependencies and .env files out of the build context, which makes "
        "builds smaller and faster. If your Dockerfile copies one of the listed paths on purpose, delete that line.",
        (FixFile(".dockerignore", MODE_FILE, "\n".join(_ignored(ctx.files)) + "\n"),),
        addresses=("docker_build_step_failed", "build_timed_out", "recommended"),
    )


def _called_scripts(ctx: FixContext) -> list[str]:
    found: list[str] = []
    for name in ("Procfile", "Dockerfile"):
        for path in _SCRIPT_CALL.findall(ctx.read(name) or ""):
            if path not in found and ".." not in path.split("/"):
                found.append(path)
    return found


def executable_start_script(ctx: FixContext) -> FixProposal | None:
    stuck = [p for p in _called_scripts(ctx) if ctx.tree.modes.get(p) == MODE_FILE]
    if not stuck:
        return None
    files = tuple(FixFile(p, MODE_EXEC, None, previous_mode=MODE_FILE) for p in stuck)
    names = ", ".join(stuck)
    return FixProposal(
        "executable-start-script", f"Make {names} executable",
        f"{names} is run as a command but is not marked executable in git, so the start fails with \"Permission denied\". "
        "This changes the file mode from 100644 to 100755 and nothing else.",
        files, addresses=("app_crashed_on_start", "docker_build_step_failed", "buildpacks_no_start_entry"),
    )
