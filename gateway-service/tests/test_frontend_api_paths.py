"""Every API call the dashboard makes must hit a gateway route exactly: same method, same path,
including the trailing slash. A slash mismatch still "works" through a 307 redirect, but doubles
every request (the infra page polls), and a call with no route at all fails only at runtime."""

import re
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[2] / "launchpad-frontend"
CALL = re.compile(r"apiClient\.(get|post|put|patch|delete)\(\s*[`'\"](/api/[^`'\"]*)[`'\"]")
SAMPLE_ID = "01a26114-f7fb-7e9e-96aa-8f3789bc20f1"


def _frontend_calls():
    for path in sorted(FRONTEND.glob("**/*.ts*")):
        if "node_modules" in path.parts or ".next" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for m in CALL.finditer(text):
            url = re.sub(r"\$\{[^}]+\}", SAMPLE_ID, m.group(2)).split("?")[0]
            line = text[: m.start()].count("\n") + 1
            yield f"{path.relative_to(FRONTEND)}:{line}", m.group(1).upper(), url


def _route_table(app):
    """(method, compiled path) for every operation, from the app's own OpenAPI document, so it
    does not depend on how FastAPI stores included routers internally."""
    table = []
    for path, operations in app.openapi()["paths"].items():
        pattern = re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(path)) + "$")
        table.extend((method.upper(), pattern) for method in operations)
    return table


def _matches(table, method, url):
    return any(m == method and pattern.match(url) for m, pattern in table)


@pytest.mark.skipif(not FRONTEND.is_dir(), reason="launchpad-frontend not checked out")
def test_every_dashboard_api_call_has_an_exact_gateway_route():
    import main

    table = _route_table(main.app)
    calls = list(_frontend_calls())
    assert calls, "found no apiClient calls; the pattern is out of date"
    problems = []
    for where, method, url in calls:
        if _matches(table, method, url):
            continue
        other = url[:-1] if url.endswith("/") else url + "/"
        hint = "trailing slash differs" if _matches(table, method, other) else "no such route"
        problems.append(f"{method} {url} ({hint}) at launchpad-frontend/{where}")
    assert not problems, "\n".join(problems)
