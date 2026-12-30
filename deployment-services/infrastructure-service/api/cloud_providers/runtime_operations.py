"""Allowlisted serverless-container runtime operations, rendered from per-provider template data.

application-service asks for an operation by name (deploy, wait, rollback, sleep, wake, logs,
metrics, domain); infrastructure-service renders the provider's request(s) from
`<provider>/runtime_operations.json`, executes them with the provider credential it alone
holds, and returns only the normalized fields the template names. The templates are the
allowlist: no other call can be made, and app-service never sees a cloud credential.

Template language (data, not code):
- a string that is exactly "{key}" becomes the context value with its type (int, list, dict);
- any other string is str.format'ed from the context;
- {"$each": key, "as": template} maps over a dict context value ({key}/{value} per item);
- {"$concat": [a, b, ...]} joins rendered lists.
Values can never carry template sequences, and every parameter is validated against PARAMS.

An operation may declare "context": "build" (in-account image builds: Cloud Build, ACR Tasks), and its
steps then render from adapter.build_context instead of adapter.runtime_context. A normalize rule
{"path": ..., "map": {...}, "default": ...} translates a provider's status into Launchpad's words.
"""
import json
import re
import time
from pathlib import Path

PROVIDERS_DIR = Path(__file__).resolve().parent

_HOST = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+"
PARAMS = {
    "service": re.compile(r"[a-z]([a-z0-9-]{0,47}[a-z0-9])?"),
    "image": re.compile(_HOST + r"(:\d+)?(/[a-z0-9._-]+)+(:[A-Za-z0-9._-]{1,128}|@sha256:[0-9a-f]{64})"),
    "port": (1, 65535),
    "cpu": re.compile(r"(0\.25|0\.5|1|2|4)"),
    "memory_mib": (128, 16384),
    "max_instances": (1, 100),
    "env": "env",
    "secret_env": "secret_env",
    "args": "args",
    "revision": re.compile(r"[a-zA-Z0-9][a-zA-Z0-9/._-]{0,250}"),
    "domain": re.compile(_HOST),
    "lines": (1, 1000),
    "since": re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"),
    "build_id": re.compile(r"[a-z0-9][a-z0-9-]{0,63}"),
    "build_ref": re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,127}"),
    "source": re.compile(r"(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9/._-]{0,250}"),
    "dockerfile": re.compile(r"(?!.*\.\.)[A-Za-z0-9._][A-Za-z0-9/._-]{0,250}"),
    "image_name": re.compile(r"[a-z0-9]+([._/-][a-z0-9]+)*:[A-Za-z0-9._-]{1,128}"),
    "timeout_seconds": (300, 28800),
    "until": re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"),
}
MAX_ARGS, MAX_ARG_LENGTH = 64, 255
OPTIONAL_PARAMS = {"args": []}
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_SECRET_REF = re.compile(r"[A-Za-z0-9/:._-]{1,512}")
_TEMPLATE_SEQUENCE = re.compile(r"\$\{|%\{|\{\{")
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_TYPED_PLACEHOLDER = re.compile(r"\{(\w+)(?::(number))?\}")
_UNSAFE_IN_URL = re.compile(r"[\s?#]|\.\.")


class RuntimeOperationError(Exception):
    pass


def load_operations(provider_id) -> dict:
    path = PROVIDERS_DIR / provider_id / "runtime_operations.json"
    if not path.is_file():
        return {}
    return {k: v for k, v in json.loads(path.read_text()).items() if not k.startswith(("_", "$"))}


def load_context_templates(provider_id) -> dict:
    path = PROVIDERS_DIR / provider_id / "runtime_operations.json"
    return json.loads(path.read_text()).get("$context", {}) if path.is_file() else {}


def operation_context(provider_id, base, params) -> dict:
    ctx = {**base, **params}
    if "memory_mib" in params:
        ctx["memory_gib"] = f"{params['memory_mib'] / 1024:g}"
    for key, template in load_context_templates(provider_id).items():
        if all(name in ctx for name in _PLACEHOLDER.findall(template)):
            ctx[key] = _render_url(template, ctx)
    return ctx


def _check_value(name, value):
    if isinstance(value, str) and _TEMPLATE_SEQUENCE.search(value):
        raise RuntimeOperationError(f"parameter {name} carries a template sequence")


def validate_params(required, params) -> dict:
    clean = {}
    for name in required:
        if name not in params:
            raise RuntimeOperationError(f"missing parameter {name}")
        value, rule = params[name], PARAMS[name]
        if rule == "env":
            if not isinstance(value, dict) or not all(
                isinstance(k, str) and _ENV_NAME.fullmatch(k) and isinstance(v, str) and len(v) <= 32768
                for k, v in value.items()
            ):
                raise RuntimeOperationError("invalid env")
        elif rule == "args":
            if not isinstance(value, list) or len(value) > MAX_ARGS or not all(
                isinstance(a, str) and 0 < len(a) <= MAX_ARG_LENGTH and "\x00" not in a for a in value
            ):
                raise RuntimeOperationError("invalid args")
        elif rule == "secret_env":
            if not isinstance(value, dict) or not all(
                isinstance(k, str) and _ENV_NAME.fullmatch(k) and isinstance(v, str) and _SECRET_REF.fullmatch(v)
                for k, v in value.items()
            ):
                raise RuntimeOperationError("invalid secret_env")
        elif isinstance(rule, tuple):
            if not isinstance(value, int) or isinstance(value, bool) or not rule[0] <= value <= rule[1]:
                raise RuntimeOperationError(f"invalid {name}")
        elif not isinstance(value, str) or not rule.fullmatch(value):
            raise RuntimeOperationError(f"invalid {name}")
        if isinstance(value, dict):
            for k, v in value.items():
                _check_value(f"{name}.{k}", v)
        _check_value(name, value)
        clean[name] = value
    return clean


def render(node, ctx):
    if isinstance(node, str):
        whole = _TYPED_PLACEHOLDER.fullmatch(node)
        if whole:
            value = ctx[whole.group(1)]
            return float(value) if whole.group(2) == "number" else value
        return node.format(**ctx)
    if isinstance(node, list):
        return [render(item, ctx) for item in node]
    if isinstance(node, dict):
        if "$each" in node:
            source = ctx[node["$each"]]
            return [render(node["as"], {**ctx, "key": k, "value": v}) for k, v in source.items()]
        if "$concat" in node:
            return [item for part in node["$concat"] for item in render(part, ctx)]
        return {(k.format(**ctx) if "{" in k else k): render(v, ctx) for k, v in node.items()}
    return node


def _render_url(template, ctx):
    for key in _PLACEHOLDER.findall(template):
        value = str(ctx[key])
        if _UNSAFE_IN_URL.search(value) and not key.endswith("_base"):
            raise RuntimeOperationError(f"{key} is not safe in a URL")
    return template.format(**ctx)


def render_request(step, ctx) -> dict:
    request = {
        "method": step["method"],
        "url": _render_url(step["url"], ctx),
        "audience": step["audience"],
    }
    if "query" in step:
        request["query"] = {k: str(render(v, ctx)) for k, v in step["query"].items()}
    if "body" in step:
        request["body"] = render(step["body"], ctx)
    if "form" in step:
        request["form"] = {k: str(render(v, ctx)) for k, v in step["form"].items()}
    return request


def _dig(data, path):
    for part in path.split(".") if path else []:
        if isinstance(data, list):
            data = data[int(part)] if part.isdigit() and int(part) < len(data) else None
        elif isinstance(data, dict):
            data = data.get(part)
        else:
            return None
        if data is None:
            return None
    return data


def normalize(spec, response, ctx=None) -> dict:
    out = {}
    for key, rule in spec.items():
        if isinstance(rule, str):
            out[key] = _dig(response, rule)
            continue
        if "const" in rule:
            out[key] = rule["const"]
            continue
        if "context" in rule:
            out[key] = (ctx or {}).get(rule["context"])
            continue
        value = _dig(response, rule["path"])
        if "map" in rule:
            out[key] = rule["map"].get(value, rule.get("default"))
            continue
        if "fields" in rule:
            out[key] = [
                {field: _dig(item, str(where)) for field, where in rule["fields"].items()}
                for item in (value or [])
            ]
        elif value is not None and "format" in rule:
            out[key] = rule["format"].format(value)
        else:
            out[key] = value
    return out


def _response_view(response):
    try:
        body = response.json()
    except ValueError:
        body = {}
    return {"body": body if isinstance(body, dict) else {}, "headers": dict(response.headers or {})}


def _error_code(view):
    """The provider's machine-readable reason, never its message: Google's ErrorInfo reason when
    present (BILLING_DISABLED, SERVICE_DISABLED, ...), else the error code or status (Azure's
    error.code such as SubscriptionNotFound, Google's PERMISSION_DENIED)."""
    error = view["body"].get("error")
    if isinstance(error, dict):
        details = error.get("details") if isinstance(error.get("details"), list) else []
        reasons = [str(d.get("reason")) for d in details if isinstance(d, dict) and d.get("reason")]
        for code in [*reasons, error.get("code"), error.get("status")]:
            if isinstance(code, str | int) and re.fullmatch(r"[A-Za-z0-9_.]{1,64}", str(code)):
                return str(code)
    return "error"


def run_operation(operation, steps, ctx, *, token_for, session, sleep=time.sleep, clock=time.monotonic) -> dict:
    result = {}
    for index, step in enumerate(steps):
        step_ctx = {**ctx, **{k: v for k, v in result.items() if v is not None}}
        for audience in step.get("tokens_in_body", []):
            step_ctx[f"token_{audience}"] = token_for(audience)
        if "poll" in step:
            result.update(_poll(operation, step, step_ctx, token_for, session, sleep, clock))
            continue
        view = _send(operation, index, render_request(step, step_ctx), token_for, session, step.get("ok", [200, 201, 202]))
        result.update(normalize(step.get("normalize", {}), view, step_ctx))
    return {key: value for key, value in result.items() if key in _public_keys(steps)}


def _public_keys(steps):
    return {key for step in steps for key in step.get("normalize", {}) if not key.startswith("_")}


def _send(operation, index, request, token_for, session, ok):
    headers = {"Authorization": f"Bearer {token_for(request['audience'])}"} if request["audience"] else {}
    response = session.request(
        request["method"], request["url"], params=request.get("query"), json=request.get("body"),
        data=request.get("form"), headers=headers, timeout=30,
    )
    view = _response_view(response)
    if response.status_code not in ok:
        raise RuntimeOperationError(
            f"{operation} step {index + 1} failed: {_error_code(view)} (HTTP {response.status_code})"
        )
    return view


def _poll(operation, step, ctx, token_for, session, sleep, clock):
    poll = step["poll"]
    deadline = clock() + poll["timeout_seconds"]
    while True:
        view = _send(operation, 0, render_request(step, ctx), token_for, session, step.get("ok", [200]))
        state = _dig(view, poll["path"])
        if state in poll.get("fail", []):
            raise RuntimeOperationError(f"{operation} ended in state {state}")
        if state in poll["done"]:
            return normalize(step.get("normalize", {}), view, ctx)
        if clock() >= deadline:
            raise RuntimeOperationError(f"{operation} did not finish in {poll['timeout_seconds']}s")
        sleep(poll["interval_seconds"])


DEFAULT_KINDS = ("containers",)


def operation_kinds(provider_id, operation) -> tuple:
    spec = load_operations(provider_id).get(operation)
    return tuple(spec.get("kinds", DEFAULT_KINDS)) if spec else DEFAULT_KINDS


def operation_names(provider_id) -> list[str]:
    return sorted(load_operations(provider_id))


def execute(adapter, infra, environment, operation, params, *, session=None, sleep=time.sleep, clock=time.monotonic):
    import requests

    operations = load_operations(adapter.provider_id)
    if operation not in operations:
        raise RuntimeOperationError(f"{adapter.label} has no runtime operation {operation!r}")
    spec = operations[operation]
    given = params if isinstance(params, dict) else {}
    defaults = {k: v for k, v in OPTIONAL_PARAMS.items() if k in spec["params"]}
    clean = validate_params(spec["params"], {**defaults, **given})
    base = adapter.build_context(infra, environment) if spec.get("context") == "build" \
        else adapter.runtime_context(infra, environment)
    ctx = operation_context(adapter.provider_id, base, clean)
    tokens = {}

    def token_for(audience):
        if audience not in tokens:
            tokens[audience] = adapter.runtime_token(infra, audience)
        return tokens[audience]

    return run_operation(operation, spec["steps"], ctx, token_for=token_for, session=session or requests.Session(),
                         sleep=sleep, clock=clock)
