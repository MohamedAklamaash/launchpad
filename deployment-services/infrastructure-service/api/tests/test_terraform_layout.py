import re

import pytest
from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.terraform_examples import (
    example_databases,
    example_infra,
    stale_examples,
)
from api.cloud_providers.terraform_layout import (
    DATABASE_OUTPUT_LOG_NAMES,
    ENVIRONMENT_OUTPUTS,
    OUTPUT_LOG_NAMES,
    ROLES,
    resource_name,
)

LAYOUT_ADAPTERS = [a for a in ADAPTERS.values() if a.terraform_layout is not None]


def test_golden_roots_match_the_renderer():
    assert stale_examples() == [], (
        "rendered Terraform roots drifted; run "
        "`python -m api.cloud_providers.terraform_examples --write` from infrastructure-service/"
    )


# F10 VM kind (#280): lp-mc-refresh adds these ids to shared/cloud_catalog.py. Drop each one here
# once the catalog lists it; the test below then requires it.
PENDING_CATALOG = {"ec2", "gce", "azure_vm"}


def test_aws_keeps_its_own_generator_for_ecs_and_eks():
    aws = ADAPTERS["aws"]
    assert aws.layout_for("ecs_fargate") is None and aws.layout_for("eks") is None
    assert aws.layout_for("ec2") is not None
    assert aws.uses_platform_edge_for("ecs_fargate") and not aws.uses_platform_edge_for("ec2")
    assert {a.provider_id for a in LAYOUT_ADAPTERS} == {"aws", "gcp", "azure"}


@pytest.mark.parametrize("adapter", LAYOUT_ADAPTERS, ids=lambda a: a.provider_id)
def test_layout_matches_the_catalog(adapter):
    layout = adapter.terraform_layout
    catalog_compute = set(adapter.catalog.compute_ids())
    assert set(layout.compute) - PENDING_CATALOG <= catalog_compute
    assert set(layout.databases) <= {engine for engine, _ in adapter.catalog.databases}
    assert {"network", "identity", "registry"} <= set(layout.roles) <= set(ROLES)
    if adapter.provider_id != "aws":
        assert catalog_compute <= set(layout.compute)
        assert set(layout.databases) == {engine for engine, _ in adapter.catalog.databases}


def test_pending_ids_are_dropped_once_the_catalog_has_them():
    listed = {c for a in ADAPTERS.values() for c in a.catalog.compute_ids()}
    assert not PENDING_CATALOG & listed, f"remove {sorted(PENDING_CATALOG & listed)} from PENDING_CATALOG"


def test_docker_hosts_share_one_cloud_init():
    from api.cloud_providers.terraform_layout import INFRA_ROOT

    copies = {
        path: path.read_text()
        for path in (
            INFRA_ROOT / "aws/modules/ec2_docker/cloud-init.yaml.tftpl",
            INFRA_ROOT / "gcp/modules/gce_docker/cloud-init.yaml.tftpl",
            INFRA_ROOT / "azure/modules/vm_docker/cloud-init.yaml.tftpl",
        )
    }
    assert len(set(copies.values())) == 1, "the three Docker-host cloud-init templates drifted apart"
    text = next(iter(copies.values()))
    assert "22" not in text.replace("2.8", "") and "ssh" not in text.lower().replace("no ssh", "")


@pytest.mark.parametrize("adapter", LAYOUT_ADAPTERS, ids=lambda a: a.provider_id)
def test_vm_hosts_open_only_web_ports(adapter):
    vm_module = next(m for c, m in adapter.terraform_layout.compute.items() if c in PENDING_CATALOG)
    main = (adapter.terraform_layout.modules_dir / "modules" / vm_module / "main.tf").read_text()
    assert '"22"' not in main and "from_port   = 22" not in main and "port_range          = \"22\"" not in main


@pytest.mark.parametrize("adapter", LAYOUT_ADAPTERS, ids=lambda a: a.provider_id)
def test_every_layout_module_exists(adapter):
    layout = adapter.terraform_layout
    for module in {*layout.roles.values(), *layout.compute.values(), *layout.databases.values()}:
        assert (layout.modules_dir / "modules" / module / "main.tf").is_file(), module


@pytest.mark.parametrize("adapter", LAYOUT_ADAPTERS, ids=lambda a: a.provider_id)
@pytest.mark.parametrize("with_databases", [False, True])
def test_root_emits_the_environment_outputs(adapter, with_databases):
    compute_type = next(iter(adapter.terraform_layout.compute))
    databases = example_databases(adapter.provider_id) if with_databases else []
    hcl = adapter.render_terraform(example_infra(adapter.provider_id, compute_type), databases)
    outputs = set(re.findall(r'^output "([^"]+)"', hcl, flags=re.MULTILINE))
    expected = set(ENVIRONMENT_OUTPUTS)
    for db in databases:
        expected |= {f"{db.module_name()}_{key}" for key in ("endpoint", "port", "secret_arn")}
    assert outputs == expected
    assert 'source = "./modules/' in hcl


def test_resource_names_hash_the_full_id_never_a_prefix():
    a = "0193a6f2-7c4e-7d11-9a3b-000000000001"
    b = "0193a6f2-7c4e-7d11-9a3b-000000000002"
    assert resource_name(a) != resource_name(b)
    assert re.fullmatch(r"lp-[0-9a-f]{12}", resource_name(a))
    assert "0193a6f2" not in resource_name(a)


def test_renderer_refuses_template_sequences():
    adapter = ADAPTERS["gcp"]
    db = example_databases("gcp")[0]
    db.engine_version = "${file(\"/etc/passwd\")}"
    with pytest.raises(ValueError, match="template sequence"):
        adapter.render_terraform(example_infra("gcp", "cloud_run"), [db])


def test_renderer_refuses_an_invalid_database_name():
    db = example_databases("gcp")[0]
    db.name = 'x" }\nresource "evil" {'
    with pytest.raises(ValueError):
        ADAPTERS["gcp"].render_terraform(example_infra("gcp", "cloud_run"), [db])


def test_renderer_refuses_a_foreign_compute_type():
    with pytest.raises(ValueError, match="no Terraform (module|layout)"):
        ADAPTERS["gcp"].render_terraform(example_infra("gcp", "aks"))


def test_azure_needs_the_scripted_resource_group():
    infra = example_infra("azure", "aks")
    infra.provider_identity = {k: v for k, v in infra.provider_identity.items() if k != "resource_group"}
    with pytest.raises(ValueError, match="resource group"):
        ADAPTERS["azure"].render_terraform(infra)


def test_azure_state_account_fits_storage_naming():
    ctx = ADAPTERS["azure"].terraform_context(example_infra("azure", "aks"))
    assert re.fullmatch(r"[a-z0-9]{3,24}", ctx["state_account"])


def test_gcp_state_bucket_fits_bucket_naming():
    ctx = ADAPTERS["gcp"].terraform_context(example_infra("gcp", "cloud_run"))
    assert re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", ctx["state_bucket"])


def test_every_rendered_output_has_a_provider_neutral_log_name():
    assert set(OUTPUT_LOG_NAMES) == set(ENVIRONMENT_OUTPUTS)
    assert {f"_{key}" for key in ("endpoint", "port", "secret_arn")} == set(DATABASE_OUTPUT_LOG_NAMES)
