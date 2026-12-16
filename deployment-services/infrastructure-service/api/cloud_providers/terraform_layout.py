"""Provider-neutral Terraform root renderer for the module-vocabulary providers (GCP, Azure).

A provider contributes only data: a TerraformLayout naming its modules per role, its
backend and provider blocks, and the few extra inputs its modules need. The renderer
wires every provider the same way and emits outputs named after the Environment columns
the worker already reads (the demo simulation produces the same keys). AWS keeps its own
generator in terraform_config.py, pinned by its golden test.
"""
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from api.validators import validate_database_name

INFRA_ROOT = Path(__file__).resolve().parent.parent.parent / "infra"

ROLES = ("network", "identity", "secrets", "registry", "build")

ENVIRONMENT_OUTPUTS = {
    "vpc_id": "module.network.network_id",
    "cluster_arn": "module.compute.cluster_id",
    "alb_dns": "module.compute.endpoint",
    "ecr_repository_url": "module.registry.registry_url",
}

# The in-account image builder's outputs, the same keys for every provider (an AWS CodeBuild
# project; for layout providers the optional "build" role: Cloud Build, ACR Tasks). The build role
# renders only when the adapter says the infrastructure's policy grants it (ctx["in_account_build"]);
# without it application-service falls back or refuses.
BUILD_OUTPUT_KEYS = ("build_project", "build_source_bucket", "build_log_group")

OUTPUT_LOG_NAMES = {
    "vpc_id": "network",
    "cluster_arn": "cluster",
    "alb_dns": "endpoint",
    "ecr_repository_url": "registry",
    "build_project": "build.project",
    "build_source_bucket": "build.source",
    "build_log_group": "build.logs",
}

DATABASE_OUTPUT_LOG_NAMES = {"_endpoint": "endpoint", "_port": "port", "_secret_arn": "secret"}


def output_log_names(keys) -> list:
    names = []
    for key in keys:
        if key in OUTPUT_LOG_NAMES:
            names.append(OUTPUT_LOG_NAMES[key])
            continue
        suffix = next((s for s in DATABASE_OUTPUT_LOG_NAMES if key.startswith("db_") and key.endswith(s)), None)
        if suffix is not None:
            names.append(f"{key[: -len(suffix)]}.{DATABASE_OUTPUT_LOG_NAMES[suffix]}")
    return names


class Block(dict):
    pass


class Expr(str):
    pass


class FromContext(str):
    pass


@dataclass(frozen=True)
class TerraformLayout:
    provider_id: str
    required_providers: dict
    backend_type: str
    backend: dict
    provider_name: str
    provider: dict
    roles: dict
    compute: dict
    databases: dict
    inputs: dict = field(default_factory=dict)
    # Database engines whose instances carry Terraform-side deletion protection. A destroy first
    # re-applies them with deletion_protection = false (ctx["deletion_protection"]), then destroys.
    protected_engines: tuple = ()

    @property
    def modules_dir(self) -> Path:
        return INFRA_ROOT / self.provider_id


def protected_addresses(layout: TerraformLayout, databases) -> list:
    """The module addresses a destroy must first re-apply with deletion protection off."""
    return [f"module.{db.module_name()}" for db in databases if db.engine in layout.protected_engines]


def resource_name(entity_id) -> str:
    return f"lp-{hashlib.sha256(str(entity_id).encode()).hexdigest()[:12]}"


def _literal(value, indent: str = "  ") -> str:
    if isinstance(value, Expr):
        return str(value)
    if isinstance(value, str):
        if "${" in value or "%{" in value:
            raise ValueError(f"refusing a template sequence in a rendered value: {value!r}")
        return json.dumps(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return json.dumps(value)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_literal(v) for v in value) + "]"
    if isinstance(value, dict):
        width = max((len(json.dumps(k)) for k in value), default=0)
        body = "".join(f"{indent}  {json.dumps(k):<{width}} = {_literal(v, indent + '  ')}\n" for k, v in value.items())
        return "{\n" + body + indent + "}"
    raise TypeError(f"cannot render {type(value).__name__}")


def _body(attrs: dict, indent: str = "  ") -> str:
    runs, run = [], []
    for k, v in attrs.items():
        if isinstance(v, Block):
            continue
        run.append((k, _literal(v, indent)))
        if "\n" in run[-1][1]:
            runs.append(run)
            run = []
    runs.append(run)
    lines = []
    for run in runs:
        width = max((len(k) for k, _ in run), default=0)
        lines += [f"{indent}{k:<{width}} = {value}" for k, value in run]
    for k, v in attrs.items():
        if isinstance(v, Block):
            inner = _body(v, indent + "  ")
            lines.append(f"{indent}{k} {{\n{inner}{indent}}}" if v else f"{indent}{k} {{}}")
    return "".join(line + "\n" for line in lines)


def _block(header: str, attrs: dict) -> str:
    return f"{header} {{\n{_body(attrs)}}}\n"


def _fill(template, ctx):
    if isinstance(template, FromContext):
        return ctx[str(template)]
    if isinstance(template, Expr):
        return Expr(template.format(**ctx))
    if isinstance(template, Block):
        return Block({k: _fill(v, ctx) for k, v in template.items()})
    if isinstance(template, str):
        return template.format(**ctx)
    return template


def _filled(attrs: dict, ctx: dict) -> dict:
    return {k: _fill(v, ctx) for k, v in attrs.items()}


def _terraform_block(layout: TerraformLayout, ctx: dict) -> str:
    backend = _body(_filled(layout.backend, ctx), "    ")
    providers = "".join(
        f"    {name} = {{\n      source  = {json.dumps(source)}\n      version = {json.dumps(version)}\n    }}\n"
        for name, (source, version) in layout.required_providers.items()
    )
    return (
        "terraform {\n"
        f'  backend "{layout.backend_type}" {{\n{backend}  }}\n'
        f"  required_providers {{\n{providers}  }}\n"
        "}\n"
    )


def _module(name: str, source: str, attrs: dict) -> str:
    return _block(f'module "{name}"', {"source": source, **attrs})


def _common(ctx: dict, name: str) -> dict:
    return {
        "name": name,
        "region": ctx["region"],
        "scope": ctx["scope"],
        "labels": ctx["labels"],
    }


def _role_inputs(layout: TerraformLayout, role: str, ctx: dict) -> dict:
    return _filled(layout.inputs.get(role, {}), ctx)


def render_root(layout: TerraformLayout, ctx: dict, databases=(), modules_source: str = "./modules") -> str:
    ctx = {"deletion_protection": True, **ctx}
    compute_type = ctx["compute_type"]
    missing = {"network", "identity", "registry"} - set(layout.roles)
    if missing:
        raise ValueError(f"{layout.provider_id} layout lacks roles {sorted(missing)}")
    if databases and "secrets" not in layout.roles:
        raise ValueError(f"{layout.provider_id} layout has no secrets role for databases")
    if compute_type not in layout.compute:
        raise ValueError(f"{layout.provider_id} has no Terraform module for compute type {compute_type!r}")
    name = ctx["name"]
    src = modules_source.rstrip("/")
    parts = [_terraform_block(layout, ctx), _block(f'provider "{layout.provider_name}"', _filled(layout.provider, ctx))]

    wiring = {
        "network": {"cidr": ctx["cidr"]},
        "identity": {},
        "secrets": {},
        "registry": {},
        "build": {},
    }
    roles = [role for role in ROLES if role in layout.roles and (role != "build" or ctx.get("in_account_build"))]
    for role in roles:
        attrs = {**_common(ctx, name), **wiring[role], **_role_inputs(layout, role, ctx)}
        parts.append(_module(role, f"{src}/{layout.roles[role]}", attrs))

    parts.append(_module("compute", f"{src}/{layout.compute[compute_type]}", {
        **_common(ctx, name),
        "network_id": Expr("module.network.network_id"),
        "subnet_id": Expr("module.network.subnet_id"),
        "workload_identity": Expr("module.identity.workload_identity"),
        **_role_inputs(layout, "compute", ctx),
    }))

    outputs = dict(ENVIRONMENT_OUTPUTS)
    if "build" in roles:
        outputs.update({key: f"module.build.{key}" for key in BUILD_OUTPUT_KEYS})
    for db in databases:
        validate_database_name(db.name)
        if db.engine not in layout.databases:
            raise ValueError(f"{layout.provider_id} has no Terraform module for the {db.engine} engine")
        mod = db.module_name()
        db_ctx = {**ctx, "engine": db.engine, "allocated_storage": int(db.allocated_storage or 20)}
        parts.append(_module(mod, f"{src}/{layout.databases[db.engine]}", {
            **_common(ctx, resource_name(db.id)),
            "network_id": Expr("module.network.network_id"),
            "secret_store_id": Expr("module.secrets.secret_store_id"),
            "engine": db.engine,
            "engine_version": str(db.engine_version),
            "instance_class": str(db.instance_class),
            "db_name": db.name,
            **({"deletion_protection": bool(ctx["deletion_protection"])} if db.engine in layout.protected_engines else {}),
            **_role_inputs(layout, db.engine, db_ctx),
        }))
        outputs[f"{mod}_endpoint"] = f"module.{mod}.endpoint"
        outputs[f"{mod}_port"] = f"module.{mod}.port"
        outputs[f"{mod}_secret_arn"] = f"module.{mod}.secret_ref"

    parts.extend(f'output "{key}" {{ value = {expr} }}\n' for key, expr in outputs.items())
    return "\n".join(parts)
