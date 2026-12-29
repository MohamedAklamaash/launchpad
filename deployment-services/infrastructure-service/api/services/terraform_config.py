import json
import re
import uuid

from api.common import naming
from api.models.database import Database
from api.validators import validate_database_name, validate_eks_public_access_cidrs
from django.conf import settings
from shared.aws.cost_tags import TAG_INFRA_KEY, TAG_MANAGED_KEY
from shared.enums.orchestrator import ComputeType

EKS_SUPPORTED_CLUSTER_VERSIONS = {"1.29", "1.30", "1.31"}
DEFAULT_EKS_CLUSTER_VERSION = "1.31"
_BUILD_IMAGE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@-]{0,254}")
_LIVE_DB_STATUSES_FOR_CONFIG = ['PENDING', 'PROVISIONING', 'ACTIVE', 'ERROR']
_RANDOM_PROVIDER_BLOCK = """
    random = {
      source  = "hashicorp/random"
      version = ">=3.6,<4.0"
    }"""
_VPC_DB_NETWORK = {
    "vpc_id": "module.vpc.vpc_id", "subnet_ids": "module.vpc.private_subnet_ids", "depends_on": "module.vpc",
}
_VM_DB_NETWORK = {
    "vpc_id": "module.network.network_id", "subnet_ids": "module.network.data_subnet_ids",
    "app_sg": "module.network.app_security_group_id", "depends_on": "module.network",
}


class TerraformConfigMixin:
    @staticmethod
    def _db_module_blocks(infra_id: str, env_name: str, app_sg_id: str, skip_final_snapshot: bool = False,
                          network: dict | None = None) -> str:
        network = network or _VPC_DB_NETWORK
        app_sg_hcl = network.get("app_sg") or f'"{app_sg_id}"'
        live_dbs = TerraformConfigMixin._live_dbs_for_infra(infra_id)
        skip_final_snapshot_hcl = "true" if skip_final_snapshot else "false"

        blocks = []
        for db in live_dbs:
            validate_database_name(db.name)
            mod = db.module_name()

            if db.engine in ("postgres", "mysql"):
                blocks.append(f"""
module "{mod}" {{
  source                    = "./modules/rds"
  environment                = "{env_name}"
  engine                     = "{db.engine}"
  engine_version              = "{db.engine_version}"
  instance_class              = "{db.instance_class}"
  allocated_storage           = {db.allocated_storage}
  db_name                     = "{db.name}"
  vpc_id                      = {network["vpc_id"]}
  private_subnet_ids          = {network["subnet_ids"]}
  app_security_group_id       = {app_sg_hcl}
  final_snapshot_identifier   = "{db.final_snapshot_id}"
  skip_final_snapshot         = {skip_final_snapshot_hcl}

  depends_on = [{network["depends_on"]}]
}}

output "{mod}_endpoint" {{ value = module.{mod}.endpoint }}
output "{mod}_port" {{ value = module.{mod}.port }}
output "{mod}_secret_arn" {{ value = module.{mod}.secret_arn }}
""")
            elif db.engine == "redis":
                blocks.append(f"""
module "{mod}" {{
  source                    = "./modules/elasticache"
  environment                = "{env_name}"
  engine_version              = "{db.engine_version}"
  node_type                   = "{db.instance_class}"
  db_name                     = "{db.name}"
  vpc_id                      = {network["vpc_id"]}
  private_subnet_ids          = {network["subnet_ids"]}
  app_security_group_id       = {app_sg_hcl}

  depends_on = [{network["depends_on"]}]
}}

output "{mod}_endpoint" {{ value = module.{mod}.endpoint }}
output "{mod}_port" {{ value = module.{mod}.port }}
output "{mod}_secret_arn" {{ value = module.{mod}.secret_arn }}
""")
            elif db.engine == "docdb":
                blocks.append(f"""
module "{mod}" {{
  source                    = "./modules/docdb"
  environment                = "{env_name}"
  engine_version              = "{db.engine_version}"
  instance_class              = "{db.instance_class}"
  allocated_storage           = {db.allocated_storage}
  db_name                     = "{db.name}"
  vpc_id                      = {network["vpc_id"]}
  private_subnet_ids          = {network["subnet_ids"]}
  app_security_group_id       = {app_sg_hcl}
  final_snapshot_identifier   = "{db.final_snapshot_id}"
  skip_final_snapshot         = {skip_final_snapshot_hcl}

  depends_on = [{network["depends_on"]}]
}}

output "{mod}_endpoint" {{ value = module.{mod}.endpoint }}
output "{mod}_port" {{ value = module.{mod}.port }}
output "{mod}_secret_arn" {{ value = module.{mod}.secret_arn }}
""")
        return "\n".join(blocks)

    @staticmethod
    def _live_dbs_for_infra(infra_id: str):
        try:
            uuid.UUID(str(infra_id))
        except (ValueError, AttributeError, TypeError):
            return Database.objects.none()
        return Database.objects.filter(
            environment__infrastructure_id=infra_id,
            status__in=_LIVE_DB_STATUSES_FOR_CONFIG,
        )

    @staticmethod
    def _db_secret_arn_refs(infra_id: str) -> str:
        refs = [f"module.{db.module_name()}.secret_arn" for db in TerraformConfigMixin._live_dbs_for_infra(infra_id)]
        return "[" + ", ".join(refs) + "]"

    @staticmethod
    def _build_module_block(vars: dict, env_name: str, account_id: str | None) -> str:
        if not vars.get("in_account_build"):
            return ""
        if not account_id or not re.fullmatch(r"\d{12}", str(account_id)):
            raise ValueError(f"in-account builds need a 12-digit account_id, got {account_id!r}")
        image = getattr(settings, "CODEBUILD_BUILD_IMAGE", "")
        image_line = ""
        if image:
            if not _BUILD_IMAGE_RE.fullmatch(image):
                raise ValueError(f"CODEBUILD_BUILD_IMAGE {image!r} is not an image reference")
            image_line = f'\n  build_image        = "{image}"'
        return f"""
module "build" {{
  source             = "./modules/build"
  environment        = "{env_name}"
  account_id         = "{account_id}"
  ecr_repository_arn = module.ecr.repository_arn{image_line}
}}

output "build_project" {{ value = module.build.project_name }}
output "build_source_bucket" {{ value = module.build.source_bucket }}
output "build_log_group" {{ value = module.build.log_group_name }}
"""

    @staticmethod
    def _generate_config(vars: dict, infra_id: str, bucket: str, table: str, region: str,
                         compute_type: str, account_id: str) -> str:
        if compute_type == ComputeType.EKS:
            return TerraformConfigMixin._generate_config_eks(vars, infra_id, bucket, table, region, account_id)
        if compute_type == ComputeType.EC2:
            return TerraformConfigMixin._generate_config_ec2(vars, infra_id, bucket, table, region, account_id)
        return TerraformConfigMixin._generate_config_ecs(vars, infra_id, bucket, table, region, account_id)

    @staticmethod
    def _validate_certificate_arn(cert_arn: str, region: str, account_id: str | None) -> None:
        if not account_id or not re.fullmatch(r"\d{12}", str(account_id)):
            raise ValueError(f"certificate_arn requires a 12-digit account_id, got {account_id!r}")
        pattern = rf"arn:aws:acm:{re.escape(region)}:{re.escape(str(account_id))}:certificate/[0-9a-fA-F-]{{36}}"
        if not re.fullmatch(pattern, str(cert_arn)):
            raise ValueError(
                f"certificate_arn {cert_arn!r} is not a valid ACM certificate ARN for "
                f"region {region!r} account {account_id!r}"
            )

    @staticmethod
    def _generate_config_ecs(vars: dict, infra_id: str, bucket: str, table: str, region: str,
                             account_id: str | None = None) -> str:
        env_name = naming.environment_name(infra_id)
        db_blocks = TerraformConfigMixin._db_module_blocks(
            infra_id, env_name, vars.get("db_app_sg_id", ""), skip_final_snapshot=bool(vars.get("skip_final_snapshot", False)),
        )
        db_secret_arns = TerraformConfigMixin._db_secret_arn_refs(infra_id)

        alb_extra_vars = ""
        https_output = ""
        vpc_extra_vars = ""
        cdn_block = ""
        if vars.get("enable_cdn"):
            if not vars.get("alb_public_ingress", False):
                vpc_extra_vars = "\n  alb_public_ingress = false"
            cdn_block = f"""
module "cdn" {{
  source                = "./modules/cdn"
  environment           = "{env_name}"
  alb_dns               = module.alb.alb_dns
  alb_security_group_id = module.vpc.alb_security_group_id
}}

output "app_domain" {{ value = module.cdn.domain_name }}
output "cdn_distribution_id" {{ value = module.cdn.distribution_id }}
output "origin_verify_header" {{
  value     = module.cdn.origin_verify_header
  sensitive = true
}}
"""
        certificate_arn = vars.get("certificate_arn")
        if vars.get("enable_https") and certificate_arn:
            TerraformConfigMixin._validate_certificate_arn(certificate_arn, region, account_id)
            alb_extra_vars = f'\n  enable_https           = true\n  certificate_arn        = "{certificate_arn}"'
            https_output = '\noutput "https_listener_arn" { value = module.alb.https_listener_arn }'
        build_block = TerraformConfigMixin._build_module_block(vars, env_name, account_id)

        return f"""
terraform {{
  backend "s3" {{
    bucket         = "{bucket}"
    key            = "infra/{infra_id}/terraform.tfstate"
    region         = "{region}"
    dynamodb_table = "{table}"
    encrypt        = true
  }}
  required_providers {{
    aws = {{
      source  = "hashicorp/aws"
      version = ">=5.13,<6.0"
    }}
    random = {{
      source  = "hashicorp/random"
      version = ">=3.6,<4.0"
    }}
  }}
}}

provider "aws" {{
  region = {json.dumps(str(vars.get('aws_region', 'us-west-2')))}
  
  default_tags {{
    tags = {{
      Environment        = "{env_name}"
      InfraID            = "{infra_id}"
      "{TAG_INFRA_KEY}"  = "{infra_id}"
      "{TAG_MANAGED_KEY}" = "true"
      ManagedBy          = "launchpad"
      Owner              = "{vars.get('owner', 'unknown')}"
    }}
  }}
}}

module "vpc" {{
  source      = "./modules/vpc"
  environment = "{env_name}"
  vpc_cidr    = "{vars.get('vpc_cidr', '10.0.0.0/16')}"{vpc_extra_vars}
}}

module "iam" {{
  source          = "./modules/iam"
  environment     = "{env_name}"
  db_secret_arns  = {db_secret_arns}
}}

module "ecs" {{
  source             = "./modules/ecs"
  environment        = "{env_name}"
  vpc_id             = module.vpc.vpc_id
  private_subnet_ids = module.vpc.private_subnet_ids
  
  depends_on = [module.vpc]
}}

module "alb" {{
  source                 = "./modules/alb"
  environment            = "{env_name}"
  vpc_id                 = module.vpc.vpc_id
  public_subnet_ids      = module.vpc.public_subnet_ids
  alb_security_group_id  = module.vpc.alb_security_group_id{alb_extra_vars}
  
  depends_on = [module.vpc]
}}

module "ecr" {{
  source      = "./modules/ecr"
  environment = "{env_name}"
}}

output "vpc_id" {{ value = module.vpc.vpc_id }}
output "cluster_arn" {{ value = module.ecs.cluster_arn }}
output "alb_arn" {{ value = module.alb.alb_arn }}
output "alb_dns" {{ value = module.alb.alb_dns }}
output "target_group_arn" {{ value = module.alb.target_group_arn }}
output "ecr_repository_url" {{ value = module.ecr.repository_url }}
output "ecs_task_execution_role_arn" {{ value = module.iam.ecs_task_execution_role_arn }}
output "alb_security_group_id" {{ value = module.vpc.alb_security_group_id }}{https_output}
{cdn_block}{db_blocks}{build_block}"""

    @staticmethod
    def _generate_config_eks(vars: dict, infra_id: str, bucket: str, table: str, region: str,
                             account_id: str) -> str:
        env_name = naming.environment_name(infra_id)

        if not re.fullmatch(r"\d{12}", str(account_id)):
            raise ValueError(f"account_id must be a 12-digit AWS account id, got {account_id!r}")

        cluster_version = str(vars.get("cluster_version", DEFAULT_EKS_CLUSTER_VERSION))
        if cluster_version not in EKS_SUPPORTED_CLUSTER_VERSIONS:
            raise ValueError(
                f"Unsupported EKS cluster_version {cluster_version!r}; "
                f"allowed: {sorted(EKS_SUPPORTED_CLUSTER_VERSIONS)}"
            )
        validate_eks_public_access_cidrs(settings.EKS_PUBLIC_ACCESS_CIDRS)
        public_access_cidrs = list(settings.EKS_PUBLIC_ACCESS_CIDRS)
        provisioner_role_arn = f"arn:aws:iam::{account_id}:role/LaunchpadDeploymentRole"
        build_block = TerraformConfigMixin._build_module_block(vars, env_name, account_id)

        return f"""
terraform {{
  backend "s3" {{
    bucket         = "{bucket}"
    key            = "infra/{infra_id}/terraform.tfstate"
    region         = "{region}"
    dynamodb_table = "{table}"
    encrypt        = true
  }}
  required_providers {{
    aws = {{
      source  = "hashicorp/aws"
      version = ">= 5.79"
    }}
  }}
}}

provider "aws" {{
  region = {json.dumps(str(vars.get('aws_region', 'us-west-2')))}

  default_tags {{
    tags = {{
      Environment        = "{env_name}"
      InfraID            = "{infra_id}"
      "{TAG_INFRA_KEY}"  = "{infra_id}"
      "{TAG_MANAGED_KEY}" = "true"
      ManagedBy          = "launchpad"
      Owner              = "{vars.get('owner', 'unknown')}"
    }}
  }}
}}

module "vpc" {{
  source                 = "./modules/vpc"
  environment            = "{env_name}"
  vpc_cidr               = {json.dumps(str(vars.get('vpc_cidr', '10.0.0.0/16')))}
  enable_elb_subnet_tags = true
}}

module "iam" {{
  source      = "./modules/iam"
  environment = "{env_name}"
}}

module "eks" {{
  source               = "./modules/eks"
  environment          = "{env_name}"
  cluster_name         = "{env_name}"
  cluster_version      = "{cluster_version}"
  subnet_ids           = module.vpc.private_subnet_ids
  public_access_cidrs  = {json.dumps(public_access_cidrs)}
  provisioner_role_arn = "{provisioner_role_arn}"

  depends_on = [module.vpc]
}}

module "ecr" {{
  source      = "./modules/ecr"
  environment = "{env_name}"
}}

output "vpc_id" {{ value = module.vpc.vpc_id }}
output "cluster_arn" {{ value = module.eks.cluster_arn }}
output "cluster_name" {{ value = module.eks.cluster_name }}
output "cluster_endpoint" {{ value = module.eks.cluster_endpoint }}
output "ecr_repository_url" {{ value = module.ecr.repository_url }}
{build_block}"""

    @staticmethod
    def _generate_config_ec2(vars: dict, infra_id: str, bucket: str, table: str, region: str,
                             account_id: str) -> str:
        """The network, instance profile, registry and image builder every EC2 app shares. The
        instances themselves are launched per application by application-service."""
        env_name = naming.environment_name(infra_id)
        if not re.fullmatch(r"\d{12}", str(account_id)):
            raise ValueError(f"account_id must be a 12-digit AWS account id, got {account_id!r}")
        build_block = TerraformConfigMixin._build_module_block(vars, env_name, account_id)
        db_blocks = TerraformConfigMixin._db_module_blocks(
            infra_id, env_name, "", skip_final_snapshot=bool(vars.get("skip_final_snapshot", False)),
            network=_VM_DB_NETWORK,
        )
        db_secret_arns = TerraformConfigMixin._db_secret_arn_refs(infra_id)
        has_databases = bool(settings.EC2_DATABASES_ENABLED) or TerraformConfigMixin._live_dbs_for_infra(infra_id).exists()
        random_provider = _RANDOM_PROVIDER_BLOCK if has_databases else ""
        network_databases = "\n  databases = true" if has_databases else ""

        return f"""
terraform {{
  backend "s3" {{
    bucket         = "{bucket}"
    key            = "infra/{infra_id}/terraform.tfstate"
    region         = "{region}"
    dynamodb_table = "{table}"
    encrypt        = true
  }}
  required_providers {{
    aws = {{
      source  = "hashicorp/aws"
      version = ">=5.13,<6.0"
    }}{random_provider}
  }}
}}

provider "aws" {{
  region = {json.dumps(str(vars.get('aws_region', 'us-west-2')))}

  default_tags {{
    tags = {{
      Environment        = "{env_name}"
      InfraID            = "{infra_id}"
      "{TAG_INFRA_KEY}"  = "{infra_id}"
      "{TAG_MANAGED_KEY}" = "true"
      ManagedBy          = "launchpad"
      Owner              = "{vars.get('owner', 'unknown')}"
    }}
  }}
}}

module "network" {{
  source = "./modules/vm_network"
  name   = "{env_name}"
  region = {json.dumps(str(vars.get('aws_region', 'us-west-2')))}
  scope  = "{account_id}"
  cidr   = {json.dumps(str(vars.get('vpc_cidr', '10.0.0.0/16')))}{network_databases}
}}

module "ecr" {{
  source      = "./modules/ecr"
  environment = "{env_name}"
}}

module "identity" {{
  source         = "./modules/vm_identity"
  name           = "{env_name}"
  region         = {json.dumps(str(vars.get('aws_region', 'us-west-2')))}
  scope          = "{account_id}"
  repository_arn = module.ecr.repository_arn
  db_secret_arns = {db_secret_arns}
}}

output "vpc_id" {{ value = module.network.network_id }}
output "cluster_arn" {{ value = "arn:aws:ec2:{region}:{account_id}:vpc/${{module.network.network_id}}" }}
output "ecr_repository_url" {{ value = module.ecr.repository_url }}
{db_blocks}{build_block}"""
