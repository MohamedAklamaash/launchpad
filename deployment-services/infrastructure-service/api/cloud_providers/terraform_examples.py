"""Golden Terraform roots for every module-vocabulary provider and compute type.

The committed infra/<provider>/examples/<compute>/main.tf files are exactly what the
worker would render for a fixed infrastructure, except that modules are sourced from
../../modules. CI runs terraform fmt -check and validate on them, which checks every
module call the renderer makes; test_terraform_layout fails when they drift.

    python -m api.cloud_providers.terraform_examples --write   (from infrastructure-service/)
"""
import argparse
import sys
from types import SimpleNamespace

from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.terraform_layout import INFRA_ROOT

EXAMPLE_INFRA_ID = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"

EXAMPLE_INFRAS = {
    "aws": {"code": "123456789012", "region": "us-east-1", "provider_identity": {"account_id": "123456789012"}},
    "gcp": {"code": "acme-shop-prod", "region": "us-central1", "provider_identity": {
        "project_id": "acme-shop-prod",
        "service_account_email": "launchpad-deployer@acme-shop-prod.iam.gserviceaccount.com",
    }},
    "azure": {"code": "6f1c2a9e-3b7d-4e58-9c1a-2d4b6e8f0a13", "region": "westeurope", "provider_identity": {
        "tenant_id": "0a4e9c7b-1d2f-4a6b-8e3c-5f7d9b1a2c4e",
        "subscription_id": "6f1c2a9e-3b7d-4e58-9c1a-2d4b6e8f0a13",
        "client_id": "9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b",
        "resource_group": "launchpad-acme",
    }},
}


class ExampleDatabase(SimpleNamespace):
    def module_name(self):
        return f"db_{self.id[-8:]}"


def example_databases(provider_id):
    layout = ADAPTERS[provider_id].terraform_layout
    options = ADAPTERS[provider_id].catalog.database_options
    return [
        ExampleDatabase(
            id=f"0193a6f2-7c4e-7d11-9a3b-00000000000{n}", name=f"app{engine}", engine=engine,
            engine_version=options[engine]["versions"][0], instance_class=options[engine]["instance_classes"][0],
            allocated_storage=20 if engine != "redis" else None,
        )
        for n, engine in enumerate(("postgres", "mysql", "redis"), start=1)
        if engine in layout.databases
    ]


def example_infra(provider_id, compute_type):
    # At the current policy version, so the examples (and CI's terraform validate) include every
    # role the policy grants, the in-account build role among them.
    return SimpleNamespace(
        id=EXAMPLE_INFRA_ID, compute_type=compute_type, metadata={},
        policy_version=ADAPTERS[provider_id].current_policy_version(), **EXAMPLE_INFRAS[provider_id],
    )


def render_examples():
    rendered = {}
    for provider_id, adapter in ADAPTERS.items():
        if adapter.terraform_layout is None:
            continue
        for compute_type in adapter.terraform_layout.compute:
            infra = example_infra(provider_id, compute_type)
            path = INFRA_ROOT / provider_id / "examples" / compute_type / "main.tf"
            rendered[path] = adapter.render_terraform(
                infra, example_databases(provider_id), modules_source="../../modules",
            )
    return rendered


def stale_examples():
    return sorted(
        str(path.relative_to(INFRA_ROOT)) for path, text in render_examples().items()
        if not path.exists() or path.read_text() != text
    )


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    if args.write:
        for path, text in render_examples().items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return 0
    stale = stale_examples()
    for path in stale:
        print(f"stale: infra/{path}", file=sys.stderr)
    return 1 if stale else 0


if __name__ == "__main__":
    import django

    django.setup()
    sys.exit(main())
