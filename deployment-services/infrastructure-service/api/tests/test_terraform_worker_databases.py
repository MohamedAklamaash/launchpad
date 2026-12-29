"""Per-engine terraform config generation, output reconciliation, and the
UPDATING/rollback-gate rules for the managed-database worker path."""
import uuid

import pytest
from api.services.terraform_worker import TerraformWorker
from shared.enums.orchestrator import ComputeType


@pytest.fixture
def make_infra_env(db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(*, env_status="ACTIVE", first_activated_at=None):
        user = User.objects.create(
            id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t", role="super_admin",
        )
        infra = Infrastructure.objects.create(
            user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
            code="123456789012", metadata={},
        )
        from django.utils import timezone
        env = Environment.objects.create(
            infrastructure=infra, status=env_status, vpc_id="vpc-abc123",
            first_activated_at=first_activated_at or (timezone.now() if env_status == "ACTIVE" else None),
        )
        return infra, env
    return _make


@pytest.fixture
def make_db_row(db):
    from api.models.database import Database

    def _make(env, *, name="primary-db", engine="postgres", status="PENDING", allocated_storage=20):
        return Database.objects.create(
            environment=env, name=name, engine=engine, engine_version="16",
            instance_class="db.t3.micro", allocated_storage=allocated_storage, status=status,
        )
    return _make


# ── config generation ──────────────────────────────────────────────────────────

def test_generate_config_includes_one_module_block_per_live_engine(make_infra_env, make_db_row):
    infra, env = make_infra_env()
    make_db_row(env, name="pg-db", engine="postgres")
    make_db_row(env, name="cache-db", engine="redis")
    make_db_row(env, name="doc-db", engine="docdb")

    config = TerraformWorker._generate_config(
        {"aws_region": "us-east-1", "vpc_cidr": "10.0.0.0/16", "db_app_sg_id": "sg-app123"},
        str(infra.id), "bucket", "table", "us-east-1",
        ComputeType.ECS_FARGATE, "123456789012",
    )
    assert 'source                    = "./modules/rds"' in config
    assert 'source                    = "./modules/elasticache"' in config
    assert 'source                    = "./modules/docdb"' in config
    assert 'app_security_group_id       = "sg-app123"' in config


def test_generate_config_excludes_deleting_and_deleted_rows(make_infra_env, make_db_row):
    infra, env = make_infra_env()
    live = make_db_row(env, name="live-db", status="ACTIVE")
    deleting = make_db_row(env, name="deleting-db", status="DELETING")
    deleted = make_db_row(env, name="deleted-db", status="DELETED")

    config = TerraformWorker._generate_config(
        {"aws_region": "us-east-1", "vpc_cidr": "10.0.0.0/16"},
        str(infra.id), "bucket", "table", "us-east-1",
        ComputeType.ECS_FARGATE, "123456789012",
    )
    assert f'module "{live.module_name()}"' in config
    assert f'module "{deleting.module_name()}"' not in config
    assert f'module "{deleted.module_name()}"' not in config


def test_generate_config_rejects_invalid_database_name(make_infra_env, make_db_row):
    infra, env = make_infra_env()
    row = make_db_row(env)
    # Bypass API validation to simulate a row written before the check existed.
    from api.models.database import Database
    Database.objects.filter(id=row.id).update(name="INVALID NAME!")

    with pytest.raises(ValueError):
        TerraformWorker._generate_config(
            {"aws_region": "us-east-1", "vpc_cidr": "10.0.0.0/16"},
            str(infra.id), "bucket", "table", "us-east-1",
        ComputeType.ECS_FARGATE, "123456789012",
        )


def test_generate_config_with_no_databases_omits_db_secret_arns(make_infra_env):
    infra, _env = make_infra_env()
    config = TerraformWorker._generate_config(
        {"aws_region": "us-east-1", "vpc_cidr": "10.0.0.0/16"},
        str(infra.id), "bucket", "table", "us-east-1",
        ComputeType.ECS_FARGATE, "123456789012",
    )
    assert "db_secret_arns  = []" in config


# ── EC2 (Docker host): the same modules in the infra's one VPC ────────────────

def _ec2_config(infra, **extra):
    return TerraformWorker._generate_config(
        {"aws_region": "us-east-1", "vpc_cidr": "10.0.0.0/16", **extra},
        str(infra.id), "bucket", "table", "us-east-1", ComputeType.EC2, "123456789012",
    )


def test_ec2_config_puts_each_database_in_the_infra_vpc_open_only_to_the_app_clients_group(make_infra_env, make_db_row):
    infra, env = make_infra_env()
    pg = make_db_row(env, name="pg-db", engine="postgres")
    my = make_db_row(env, name="my-db", engine="mysql")

    config = _ec2_config(infra)

    assert config.count('source                    = "./modules/rds"') == 2
    assert config.count("vpc_id                      = module.network.network_id") == 2
    assert config.count("private_subnet_ids          = module.network.data_subnet_ids") == 2
    assert config.count("app_security_group_id       = module.network.app_security_group_id") == 2
    assert config.count("depends_on = [module.network]") == 2
    assert 'module "vpc"' not in config and "module.vpc" not in config
    assert f"output \"{pg.module_name()}_secret_arn\"" in config and f"output \"{my.module_name()}_port\"" in config


def test_ec2_config_lets_the_instance_profile_read_exactly_the_live_database_secrets(make_infra_env, make_db_row):
    infra, env = make_infra_env()
    live = make_db_row(env, name="live-db", status="ACTIVE")
    make_db_row(env, name="going-db", status="DELETING")

    config = _ec2_config(infra)

    assert f"db_secret_arns = [module.{live.module_name()}.secret_arn]" in config


def test_ec2_config_without_databases_grants_no_secret_access(make_infra_env):
    infra, _env = make_infra_env()
    config = _ec2_config(infra)
    assert "db_secret_arns = []" in config
    assert "./modules/rds" not in config


def test_ec2_config_keeps_the_final_snapshot_unless_the_run_is_a_nuke(make_infra_env, make_db_row):
    infra, env = make_infra_env()
    row = make_db_row(env, name="keep-db")

    kept = _ec2_config(infra)
    nuked = _ec2_config(infra, skip_final_snapshot=True)

    assert "skip_final_snapshot         = false" in kept
    assert f'final_snapshot_identifier   = "{row.final_snapshot_id}"' in kept
    assert "skip_final_snapshot         = true" in nuked


def test_ec2_example_root_is_the_generator_output(db, make_infra_env):
    """infra/aws/examples/ec2 is what CI's check-terraform validates, so every module call the
    EC2 renderer makes (a database included) is type-checked there. Regenerate it from this
    test's output, then terraform fmt."""
    from pathlib import Path

    from api.cloud_providers.terraform_examples import EXAMPLE_INFRA_ID
    from api.models.database import Database
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure

    infra, _env = make_infra_env()
    example = Infrastructure.objects.create(
        id=EXAMPLE_INFRA_ID, user=infra.user, name="example", cloud_provider="aws", code="123456789012",
        metadata={}, compute_type=ComputeType.EC2,
    )
    env = Environment.objects.create(infrastructure=example, status="ACTIVE", vpc_id="vpc-1")
    Database.objects.create(
        id="0193a6f2-7c4e-7d11-9a3b-000000000001", environment=env, name="orders", engine="postgres",
        engine_version="16", instance_class="db.t3.micro", allocated_storage=20, status="ACTIVE",
    )
    config = TerraformWorker._generate_config(
        {"aws_region": "us-east-1", "vpc_cidr": "10.0.0.0/16", "in_account_build": True},
        EXAMPLE_INFRA_ID, "launchpad-tf-state-123456789012-us-east-1", "launchpad-tf-locks-123456789012-us-east-1",
        "us-east-1", ComputeType.EC2, "123456789012",
    )
    committed = Path(__file__).resolve().parents[2] / "infra" / "aws" / "examples" / "ec2" / "main.tf"

    def normalized(hcl):
        return [" ".join(line.split()) for line in hcl.splitlines() if line.strip()]

    assert normalized(committed.read_text()) == normalized(config.replace('"./modules/', '"../../modules/'))


def test_ec2_config_is_unchanged_while_databases_are_off_and_none_exist(make_infra_env, settings):
    settings.EC2_DATABASES_ENABLED = False
    infra, _env = make_infra_env()
    config = _ec2_config(infra)
    assert "databases = true" not in config and "hashicorp/random" not in config


def test_ec2_config_adds_the_database_network_and_providers_once_enabled(make_infra_env, settings):
    settings.EC2_DATABASES_ENABLED = True
    infra, _env = make_infra_env()
    config = _ec2_config(infra)
    assert "databases = true" in config and 'source  = "hashicorp/random"' in config


def test_ec2_config_keeps_rendering_existing_databases_when_the_flag_is_switched_off(make_infra_env, make_db_row, settings):
    settings.EC2_DATABASES_ENABLED = False
    infra, env = make_infra_env()
    row = make_db_row(env, name="old-db", status="ACTIVE")
    config = _ec2_config(infra)
    assert f'module "{row.module_name()}"' in config and "databases = true" in config


# ── output reconciliation ────────────────────────────────────────────────────

def test_reconcile_databases_marks_active_from_outputs(make_infra_env, make_db_row):
    _infra, env = make_infra_env()
    row = make_db_row(env)
    mod = row.module_name()
    outputs = {
        f"{mod}_endpoint": {"value": "db.example.com"},
        f"{mod}_port": {"value": 5432},
        f"{mod}_secret_arn": {"value": "arn:aws:secretsmanager:us-east-1:123456789012:secret:x"},
    }
    payload = TerraformWorker._reconcile_databases(env, outputs)
    row.refresh_from_db()
    assert row.status == "ACTIVE"
    assert row.host == "db.example.com"
    assert row.port == 5432
    assert payload == [{
        "id": str(row.id), "name": row.name, "engine": row.engine,
        "host": "db.example.com", "port": 5432,
        "secret_arn": "arn:aws:secretsmanager:us-east-1:123456789012:secret:x",
        "status": "ACTIVE",
    }]


def test_reconcile_databases_marks_deleting_row_deleted(make_infra_env, make_db_row):
    _infra, env = make_infra_env()
    row = make_db_row(env, status="DELETING")
    payload = TerraformWorker._reconcile_databases(env, {})
    row.refresh_from_db()
    assert row.status == "DELETED"
    assert row.host is None
    assert payload == []  # DELETED rows are excluded from the environment.updated payload


def test_reconcile_databases_marks_missing_output_as_error(make_infra_env, make_db_row):
    _infra, env = make_infra_env()
    row = make_db_row(env, status="PROVISIONING")
    TerraformWorker._reconcile_databases(env, {})
    row.refresh_from_db()
    assert row.status == "ERROR"
    assert row.error_message


# ── UPDATING / rollback gate ─────────────────────────────────────────────────

def test_mock_provision_reconciles_pending_db_on_already_active_env(make_infra_env, make_db_row):
    """A DB create on an already-ACTIVE mock env must not be swallowed by an
    'already active' short-circuit — it has to run the UPDATING apply and resolve
    the pending row, not leave it stuck PENDING forever."""
    infra, env = make_infra_env(env_status="ACTIVE")
    row = make_db_row(env, status="PENDING")

    TerraformWorker._mock_provision(str(infra.id), infra)

    env.refresh_from_db()
    row.refresh_from_db()
    assert env.status == "ACTIVE"
    assert env.first_activated_at is not None
    assert row.status == "ACTIVE"
    assert row.host is not None
    assert row.secret_arn is not None


def test_mock_provision_deletes_pending_deletion(make_infra_env, make_db_row):
    infra, env = make_infra_env(env_status="ACTIVE")
    row = make_db_row(env, status="DELETING")

    TerraformWorker._mock_provision(str(infra.id), infra)

    row.refresh_from_db()
    assert row.status == "DELETED"
