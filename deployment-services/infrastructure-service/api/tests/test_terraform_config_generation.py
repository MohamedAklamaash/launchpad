from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from api.common import naming
from api.services import terraform_worker as tw_mod
from api.services.terraform_worker import TerraformWorker
from shared.enums.orchestrator import ComputeType

INFRA_ID = "11111111-2222-3333-4444-555555555555"
ACCOUNT_ID = "123456789012"
VARS = {"aws_region": "us-east-1", "owner": "user-1", "vpc_cidr": "10.0.0.0/16"}
ARGS = (INFRA_ID, "bucket-x", "table-x", "us-east-1")

GOLDEN_ECS = '''
terraform {
  backend "s3" {
    bucket         = "bucket-x"
    key            = "infra/11111111-2222-3333-4444-555555555555/terraform.tfstate"
    region         = "us-east-1"
    dynamodb_table = "table-x"
    encrypt        = true
  }
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">=5.13,<6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">=3.6,<4.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"
  
  default_tags {
    tags = {
      Environment        = "infra-11111111-c6426b96"
      InfraID            = "11111111-2222-3333-4444-555555555555"
      "launchpad:infra"  = "11111111-2222-3333-4444-555555555555"
      "launchpad:managed" = "true"
      ManagedBy          = "launchpad"
      Owner              = "user-1"
    }
  }
}

module "vpc" {
  source      = "./modules/vpc"
  environment = "infra-11111111-c6426b96"
  vpc_cidr    = "10.0.0.0/16"
}

module "iam" {
  source          = "./modules/iam"
  environment     = "infra-11111111-c6426b96"
  db_secret_arns  = []
}

module "ecs" {
  source             = "./modules/ecs"
  environment        = "infra-11111111-c6426b96"
  vpc_id             = module.vpc.vpc_id
  private_subnet_ids = module.vpc.private_subnet_ids
  
  depends_on = [module.vpc]
}

module "alb" {
  source                 = "./modules/alb"
  environment            = "infra-11111111-c6426b96"
  vpc_id                 = module.vpc.vpc_id
  public_subnet_ids      = module.vpc.public_subnet_ids
  alb_security_group_id  = module.vpc.alb_security_group_id
  
  depends_on = [module.vpc]
}

module "ecr" {
  source      = "./modules/ecr"
  environment = "infra-11111111-c6426b96"
}

output "vpc_id" { value = module.vpc.vpc_id }
output "cluster_arn" { value = module.ecs.cluster_arn }
output "alb_arn" { value = module.alb.alb_arn }
output "alb_dns" { value = module.alb.alb_dns }
output "target_group_arn" { value = module.alb.target_group_arn }
output "ecr_repository_url" { value = module.ecr.repository_url }
output "ecs_task_execution_role_arn" { value = module.iam.ecs_task_execution_role_arn }
output "alb_security_group_id" { value = module.vpc.alb_security_group_id }
'''


@pytest.fixture
def eks_cidrs(settings):
    settings.EKS_PUBLIC_ACCESS_CIDRS = ["203.0.113.0/24", "198.51.100.7/32"]
    return settings


@pytest.mark.django_db
def test_ecs_config_is_string_identical_to_golden():
    assert TerraformWorker._generate_config_ecs(VARS, *ARGS) == GOLDEN_ECS


@pytest.mark.django_db
def test_dispatcher_selects_ecs_from_compute_type():
    config = TerraformWorker._generate_config(VARS, *ARGS, ComputeType.ECS_FARGATE, ACCOUNT_ID)
    assert config == GOLDEN_ECS


@pytest.mark.django_db
def test_dispatcher_ignores_compute_type_smuggled_via_vars():
    tainted = {**VARS, "compute_type": "eks"}
    config = TerraformWorker._generate_config(tainted, *ARGS, ComputeType.ECS_FARGATE, ACCOUNT_ID)
    assert config == GOLDEN_ECS


@pytest.mark.django_db
def test_default_tags_carry_launchpad_infra_with_the_full_infra_id():
    config = TerraformWorker._generate_config_ecs(VARS, *ARGS)
    assert f'"launchpad:infra"  = "{INFRA_ID}"' in config
    assert f'InfraID            = "{INFRA_ID}"' in config


def test_eks_config_shape(eks_cidrs):
    config = TerraformWorker._generate_config(VARS, *ARGS, ComputeType.EKS, ACCOUNT_ID)
    assert 'module "eks"' in config
    assert 'module "vpc"' in config
    assert 'module "iam"' in config
    assert 'module "ecr"' in config
    assert 'module "alb"' not in config
    assert 'module "ecs"' not in config
    assert 'enable_elb_subnet_tags = true' in config
    assert '">= 5.79"' in config
    assert f'cluster_name         = "{naming.environment_name(INFRA_ID)}"' in config
    assert f'environment          = "{naming.environment_name(INFRA_ID)}"' in config
    assert 'cluster_version      = "1.31"' in config
    assert f'"launchpad:infra"  = "{INFRA_ID}"' in config
    assert 'public_access_cidrs  = ["203.0.113.0/24", "198.51.100.7/32"]' in config
    assert f'arn:aws:iam::{ACCOUNT_ID}:role/LaunchpadDeploymentRole' in config
    assert 'output "cluster_name"' in config
    assert 'output "ecr_repository_url"' in config


def test_eks_config_allowlists_cluster_version(eks_cidrs):
    ok = TerraformWorker._generate_config(
        {**VARS, "cluster_version": "1.30"}, *ARGS, ComputeType.EKS, ACCOUNT_ID
    )
    assert 'cluster_version      = "1.30"' in ok
    for bad in ("1.28", "1.31 ", 'evil"', "latest"):
        with pytest.raises(ValueError, match="cluster_version"):
            TerraformWorker._generate_config(
                {**VARS, "cluster_version": bad}, *ARGS, ComputeType.EKS, ACCOUNT_ID
            )


def test_eks_config_validates_account_id(eks_cidrs):
    for bad in ('12345678901"', 'evil"\n  provisioner "local-exec" {}', "12345678901", "", "abcdefghijkl"):
        with pytest.raises(ValueError, match="account_id"):
            TerraformWorker._generate_config(VARS, *ARGS, ComputeType.EKS, bad)


@pytest.mark.parametrize("bad_cidrs", [
    [],
    ["203.0.113.0/24", "0.0.0.0/0"],
    ["::/0"],
    ["0.0.0.0/1", "128.0.0.0/1"],
    ["10.0.0.0/15"],
    ["not-a-cidr"],
])
def test_eks_config_refuses_empty_invalid_or_open_cidrs(settings, bad_cidrs):
    settings.EKS_PUBLIC_ACCESS_CIDRS = bad_cidrs
    with pytest.raises(ValueError, match="EKS_PUBLIC_ACCESS_CIDRS"):
        TerraformWorker._generate_config(VARS, *ARGS, ComputeType.EKS, ACCOUNT_ID)


@pytest.mark.parametrize("good_cidrs", [
    ["203.0.113.0/24"],
    ["203.0.113.0/32", "198.51.0.0/16"],
])
def test_eks_config_accepts_narrow_cidrs(settings, good_cidrs):
    settings.EKS_PUBLIC_ACCESS_CIDRS = good_cidrs
    config = TerraformWorker._generate_config(VARS, *ARGS, ComputeType.EKS, ACCOUNT_ID)
    assert "public_access_cidrs" in config


@pytest.mark.django_db
def test_exec_tf_env_allowlist(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "super-secret")
    monkeypatch.setenv("INTERNAL_API_TOKEN", "internal-secret")
    monkeypatch.setenv("TF_LOG", "TRACE")
    captured = {}

    def fake_run(cmd, cwd, capture_output, text, env, **kwargs):
        captured.clear()
        captured.update(env)
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")

    with patch.object(tw_mod.subprocess, "run", fake_run):
        result = TerraformWorker._exec_tf(
            ["terraform", "output", "-json"],
            VARS,
            {"aws_access_key_id": "AKIATEST", "aws_secret_access_key": "s", "aws_session_token": "t"},
            INFRA_ID, "us-east-1", ACCOUNT_ID, ComputeType.ECS_FARGATE,
            ensure_backend=False,
        )

    assert result["success"]
    assert "JWT_SECRET" not in captured
    assert "INTERNAL_API_TOKEN" not in captured
    assert captured["AWS_ACCESS_KEY_ID"] == "AKIATEST"
    assert "TF_LOG" not in captured
    assert "PATH" in captured
    for key in captured:
        assert key in ("PATH", "HOME") or key.startswith(("TF_", "AWS_")), key


def _run_exec_tf_capturing():
    calls = []

    def fake_run(cmd, cwd, capture_output, text, env, **kwargs):
        files = {p.name: p.read_text() for p in Path(cwd).glob("*.tf")}
        calls.append({"cmd": list(cmd), "env": dict(env), "files": files})
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")

    with patch.object(tw_mod.subprocess, "run", fake_run):
        result = TerraformWorker._exec_tf(
            ["terraform", "output", "-json"],
            VARS,
            {"aws_access_key_id": "AKIATEST", "aws_secret_access_key": "s", "aws_session_token": "t"},
            INFRA_ID, "us-east-1", ACCOUNT_ID, ComputeType.ECS_FARGATE,
            ensure_backend=False,
        )
    assert result["success"]
    return calls


@pytest.mark.django_db
def test_exec_tf_without_endpoint_override_is_unchanged(settings, monkeypatch):
    settings.AWS_ENDPOINT_URL = ""
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://ignored:4566")
    init, command = _run_exec_tf_capturing()

    assert init["cmd"] == ["terraform", "init", "-no-color", "-input=false"]
    assert set(init["files"]) == {"main.tf"}
    assert "AWS_ENDPOINT_URL" not in init["env"]
    assert "AWS_ENDPOINT_URL" not in command["env"]


@pytest.mark.django_db
def test_exec_tf_endpoint_override_reaches_backend_and_provider(settings):
    settings.AWS_ENDPOINT_URL = "http://floci:4566"
    init, command = _run_exec_tf_capturing()

    assert init["cmd"] == ["terraform", "init", "-no-color", "-input=false", "-backend-config=use_path_style=true"]
    assert init["env"]["AWS_ENDPOINT_URL"] == "http://floci:4566"
    assert command["env"]["AWS_ENDPOINT_URL"] == "http://floci:4566"
    assert command["cmd"] == ["terraform", "output", "-json"]
    assert init["files"]["launchpad_endpoint_override.tf"] == tw_mod.ENDPOINT_OVERRIDE_TF
    assert "s3_use_path_style = true" in tw_mod.ENDPOINT_OVERRIDE_TF
    assert "endpoint" not in init["files"]["main.tf"]


VALID_CERT_ARN = f"arn:aws:acm:us-east-1:{ACCOUNT_ID}:certificate/12345678-1234-1234-1234-123456789012"


@pytest.mark.django_db
def test_enable_https_unset_is_byte_identical_to_golden():
    config = TerraformWorker._generate_config_ecs(VARS, *ARGS, ACCOUNT_ID)
    assert config == GOLDEN_ECS


@pytest.mark.django_db
def test_enable_https_true_adds_listener_vars_and_output():
    tls_vars = {**VARS, "enable_https": True, "certificate_arn": VALID_CERT_ARN}
    config = TerraformWorker._generate_config_ecs(tls_vars, *ARGS, ACCOUNT_ID)

    assert "enable_https           = true" in config
    assert f'certificate_arn        = "{VALID_CERT_ARN}"' in config
    assert 'output "https_listener_arn" { value = module.alb.https_listener_arn }' in config
    assert config.replace(
        f'\n  enable_https           = true\n  certificate_arn        = "{VALID_CERT_ARN}"', ""
    ).replace(
        '\noutput "https_listener_arn" { value = module.alb.https_listener_arn }', ""
    ) == GOLDEN_ECS


@pytest.mark.django_db
def test_missing_certificate_arn_with_enable_https_leaves_output_unmodified():
    tls_vars = {**VARS, "enable_https": True}
    config = TerraformWorker._generate_config_ecs(tls_vars, *ARGS, ACCOUNT_ID)
    assert config == GOLDEN_ECS


@pytest.mark.django_db
def test_hostile_certificate_arn_is_rejected_at_the_sink():
    hostile_arns = [
        'arn:aws:acm:us-east-1:123456789012:certificate/x"\n  provisioner "local-exec" {}',
        f"arn:aws:acm:eu-west-1:{ACCOUNT_ID}:certificate/12345678-1234-1234-1234-123456789012",
        "arn:aws:acm:us-east-1:999999999999:certificate/12345678-1234-1234-1234-123456789012",
        f"arn:aws:acm:us-east-1:{ACCOUNT_ID}:certificate/not-a-uuid",
    ]
    for arn in hostile_arns:
        tls_vars = {**VARS, "enable_https": True, "certificate_arn": arn}
        with pytest.raises(ValueError, match="certificate_arn"):
            TerraformWorker._generate_config_ecs(tls_vars, *ARGS, ACCOUNT_ID)


@pytest.mark.django_db
def test_certificate_arn_requires_a_valid_account_id():
    tls_vars = {**VARS, "enable_https": True, "certificate_arn": VALID_CERT_ARN}
    for bad_account in (None, "", "not-12-digits"):
        with pytest.raises(ValueError, match="certificate_arn|account_id"):
            TerraformWorker._generate_config_ecs(tls_vars, *ARGS, bad_account)


ENV_NAME = naming.environment_name(INFRA_ID)

GOLDEN_BUILD_BLOCK = f'''
module "build" {{
  source             = "./modules/build"
  environment        = "{ENV_NAME}"
  account_id         = "{ACCOUNT_ID}"
  ecr_repository_arn = module.ecr.repository_arn
}}

output "build_project" {{ value = module.build.project_name }}
output "build_source_bucket" {{ value = module.build.source_bucket }}
output "build_log_group" {{ value = module.build.log_group_name }}
'''


@pytest.mark.django_db
def test_in_account_build_appends_exactly_the_build_module_to_the_ecs_golden():
    config = TerraformWorker._generate_config(
        {**VARS, "in_account_build": True}, *ARGS, ComputeType.ECS_FARGATE, ACCOUNT_ID,
    )
    assert config == GOLDEN_ECS + GOLDEN_BUILD_BLOCK


def test_in_account_build_appends_exactly_the_build_module_to_the_eks_root(eks_cidrs):
    without = TerraformWorker._generate_config(VARS, *ARGS, ComputeType.EKS, ACCOUNT_ID)
    config = TerraformWorker._generate_config(
        {**VARS, "in_account_build": True}, *ARGS, ComputeType.EKS, ACCOUNT_ID,
    )
    assert "module \"build\"" not in without
    assert config == without + GOLDEN_BUILD_BLOCK


@pytest.mark.django_db
@pytest.mark.parametrize("account_id", [None, "default", "12345", "123456789012\"\n}"])
def test_in_account_build_refuses_a_non_account_id(account_id):
    with pytest.raises(ValueError, match="12-digit"):
        TerraformWorker._generate_config_ecs({**VARS, "in_account_build": True}, *ARGS, account_id)


def test_build_module_names_fit_aws_limits():
    bucket = f"{ENV_NAME}-build-src-{ACCOUNT_ID}"
    assert len(bucket) <= 63 and bucket == bucket.lower()
    assert len(f"{ENV_NAME}-build-role") <= 64


CDN_EXAMPLE = Path(__file__).resolve().parents[2] / "infra" / "aws" / "examples" / "ecs_fargate_cdn" / "main.tf"


def _cdn_config(**extra):
    return TerraformWorker._generate_config_ecs({**VARS, "enable_cdn": True, **extra}, *ARGS, ACCOUNT_ID)


def _normalized(hcl: str) -> list[str]:
    return [" ".join(line.split()) for line in hcl.splitlines() if line.strip()]


def _as_example(config: str) -> str:
    return config.replace('source      = "./modules/', 'source      = "../../modules/').replace(
        'source                 = "./modules/', 'source                 = "../../modules/'
    ).replace('source          = "./modules/', 'source          = "../../modules/').replace(
        'source             = "./modules/', 'source             = "../../modules/'
    ).replace('source                = "./modules/', 'source                = "../../modules/')


@pytest.mark.django_db
def test_cdn_example_root_is_the_generator_output():
    assert _normalized(CDN_EXAMPLE.read_text()) == _normalized(_as_example(_cdn_config()))


@pytest.mark.django_db
def test_cdn_adds_the_module_outputs_and_closes_the_public_alb():
    config = _cdn_config()
    assert 'module "cdn" {' in config
    assert "alb_dns               = module.alb.alb_dns" in config
    assert 'output "app_domain" { value = module.cdn.domain_name }' in config
    assert "sensitive = true" in config
    assert "\n  alb_public_ingress = false" in config
    assert config.replace("\n  alb_public_ingress = false", "").startswith(GOLDEN_ECS.rstrip("\n"))


@pytest.mark.django_db
def test_cdn_keeps_the_alb_public_for_legacy_platform_hostnames():
    config = _cdn_config(alb_public_ingress=True)
    assert 'module "cdn" {' in config
    assert "alb_public_ingress" not in config


@pytest.mark.parametrize("policy_version, compute, expected", [
    (None, ComputeType.ECS_FARGATE, False),
    (10, ComputeType.ECS_FARGATE, False),
    (12, ComputeType.ECS_FARGATE, False),
    (13, ComputeType.ECS_FARGATE, False),
    (14, ComputeType.ECS_FARGATE, True),
    (15, ComputeType.ECS_FARGATE, True),
    (14, ComputeType.EKS, False),
])
def test_aws_cdn_needs_the_v14_grants(policy_version, compute, expected):
    from api.cloud_providers.registry import adapter_for

    infra = SimpleNamespace(compute_type=compute, policy_version=policy_version)
    assert adapter_for("aws").app_cdn_enabled(infra) is expected


@pytest.mark.parametrize("provider", ["gcp", "azure", "byo"])
def test_other_providers_have_no_cdn_yet(provider):
    from api.cloud_providers.registry import adapter_for

    infra = SimpleNamespace(compute_type="anything", policy_version=99)
    assert adapter_for(provider).app_cdn_enabled(infra) is False


@pytest.mark.django_db
def test_build_image_override_is_rendered_only_when_set(settings):
    settings.CODEBUILD_BUILD_IMAGE = "public.ecr.aws/acme/codebuild-dind:1.2"
    config = TerraformWorker._generate_config(
        {**VARS, "in_account_build": True}, *ARGS, ComputeType.ECS_FARGATE, ACCOUNT_ID,
    )
    assert 'build_image        = "public.ecr.aws/acme/codebuild-dind:1.2"' in config


@pytest.mark.django_db
@pytest.mark.parametrize("image", ['x"\n}\nresource "y" {', "a b", "-leading"])
def test_a_hostile_build_image_is_refused(settings, image):
    settings.CODEBUILD_BUILD_IMAGE = image
    with pytest.raises(ValueError, match="CODEBUILD_BUILD_IMAGE"):
        TerraformWorker._generate_config({**VARS, "in_account_build": True}, *ARGS, ComputeType.ECS_FARGATE, ACCOUNT_ID)
