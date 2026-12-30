"""Source preflight for a Python project. The Paketo Python buildpacks install requirements.txt but
start nothing without a Procfile, so a Flask, FastAPI or Django project that has none gets one
generated from what the repository itself says (the app object and the server it already lists)."""
import re
from collections.abc import Callable

from shared.buildpacks import PYTHON_VERSIONS

from api.builds.preflight_result import KIND_PYTHON, KIND_UNKNOWN, Preflight, refuse
from api.builds.versions import available_lines, satisfiable

_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
_ENTRY_FILES = ("app.py", "main.py", "wsgi.py", "application.py", "server.py", "api.py")
_FLASK_APP = re.compile(rf"^({_IDENT})\s*(?::[^=\n]+)?=\s*(?:flask\.)?Flask\(", re.MULTILINE)
_FASTAPI_APP = re.compile(rf"^({_IDENT})\s*(?::[^=\n]+)?=\s*(?:fastapi\.)?FastAPI\(", re.MULTILINE)
_FLASK_FACTORY = re.compile(r"^def (create_app|make_app)\(", re.MULTILINE)
_FASTAPI_NESTED = ("app/main.py",)
_PY_PROJECT_FILES = ("pyproject.toml", "Pipfile")


def _requirement_names(text: str) -> set[str]:
    names = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            names.add(re.split(r"[\s\[<>=!~;@]", line, maxsplit=1)[0].lower().replace("_", "-"))
    return names


def _requested_version(files: set[str], read: Callable[[str], str | None]) -> str | None:
    if ".python-version" in files and (text := (read(".python-version") or "").strip()):
        return text.splitlines()[0].strip()
    if "runtime.txt" in files and (match := re.match(r"python-(\d[\d.]*)", (read("runtime.txt") or "").strip())):
        return match.group(1)
    return None


def _unsupported_version(files: set[str], read: Callable[[str], str | None]) -> Preflight | None:
    requested = _requested_version(files, read)
    if requested is None or satisfiable(requested, PYTHON_VERSIONS):
        return None
    return refuse(
        KIND_UNKNOWN, f"Python {requested}",
        f"This project asks for Python {requested}, which the buildpack builder does not have.",
        f"The builder has Python {available_lines(PYTHON_VERSIONS)}. Change the pinned version, or add a Dockerfile.",
    )


def _module_name(path: str) -> str:
    return path[:-3].replace("/", ".")


def _find_app(pattern: re.Pattern, tree: set[str], read: Callable[[str], str | None], extra=()) -> tuple[str, str] | None:
    for path in (*_ENTRY_FILES, *extra):
        if path in tree and (match := pattern.search(read(path) or "")):
            return _module_name(path), match.group(1)
    return None


def _django_wsgi(tree: set[str]) -> str | None:
    if "manage.py" not in tree:
        return None
    candidates = sorted(p for p in tree if p.count("/") == 1 and p.endswith("/wsgi.py"))
    package = candidates[0][: -len("/wsgi.py")] if candidates else ""
    return package if re.fullmatch(_IDENT, package) else None


def _procfile_command(packages: set[str], tree: set[str], read: Callable[[str], str | None]):
    """(command, framework label) or a Preflight refusal."""
    if "django" in packages and (package := _django_wsgi(tree)):
        return ("gunicorn", f"gunicorn {package}.wsgi --bind 0.0.0.0:$PORT", "Django")
    if "fastapi" in packages and (app := _find_app(_FASTAPI_APP, tree, read, _FASTAPI_NESTED)):
        return ("uvicorn", f"uvicorn {app[0]}:{app[1]} --host 0.0.0.0 --port $PORT", "FastAPI")
    if "flask" in packages:
        if app := _find_app(_FLASK_APP, tree, read):
            return ("gunicorn", f"gunicorn {app[0]}:{app[1]} --bind 0.0.0.0:$PORT", "Flask")
        for path in _ENTRY_FILES:
            if path in tree and (match := _FLASK_FACTORY.search(read(path) or "")):
                return ("gunicorn", f'gunicorn "{_module_name(path)}:{match.group(1)}()" --bind 0.0.0.0:$PORT', "Flask")
    return None


def _no_start(label: str) -> Preflight:
    return refuse(
        KIND_PYTHON, f"{label} without a start command",
        "Launchpad found Python requirements but nothing that says how to start the app.",
        "Add a Procfile with a line like `web: gunicorn app:app --bind 0.0.0.0:$PORT`, set a Start command in "
        "Advanced settings, or add a Dockerfile.",
        fixable_by="start_command",
    )


def classify_python(files: set[str], tree: set[str], read: Callable[[str], str | None]) -> Preflight:
    if (refused := _unsupported_version(files, read)) is not None:
        return refused
    if "Procfile" in files:
        return Preflight(KIND_PYTHON, "Python", "Launchpad will build it with the Python buildpack and run your Procfile.")
    packages = _requirement_names(read("requirements.txt") or "")
    found = _procfile_command(packages, tree, read)
    if found is None:
        return _no_start("Python project")
    server, command, framework = found
    if server not in packages:
        return refuse(
            KIND_PYTHON, f"{framework} without {server}",
            f"This is a {framework} app and Launchpad will start it with {server}, but {server} is not in requirements.txt.",
            f"Add {server} to requirements.txt, set a Start command in Advanced settings, or add a Procfile or a Dockerfile.",
            fixable_by="start_command",
        )
    return Preflight(
        KIND_PYTHON, f"Python ({framework})",
        f"This is a {framework} app with no Procfile. Launchpad will start it with {server} on the app port.",
        procfile=command,
    )


def start_plan(tree: set[str], read: Callable[[str], str | None]):
    """(server, command, framework, requirement names) for an app Launchpad can start, or None."""
    packages = _requirement_names(read("requirements.txt") or "")
    found = _procfile_command(packages, tree, read)
    return None if found is None else (*found, packages)


def python_project_manager(files: set[str]) -> Preflight | None:
    """pyproject.toml or Pipfile without requirements.txt: the builder can install them, but Launchpad
    has not run that path, so it says so instead of failing in a build."""
    if "requirements.txt" in files or not any(name in files for name in _PY_PROJECT_FILES):
        return None
    return refuse(
        KIND_UNKNOWN, "Python project without requirements.txt",
        "Launchpad builds Python projects from requirements.txt; pyproject.toml (Poetry) and Pipfile are not supported yet.",
        "Add a requirements.txt (for example `pip freeze > requirements.txt`), or add a Dockerfile.",
    )
