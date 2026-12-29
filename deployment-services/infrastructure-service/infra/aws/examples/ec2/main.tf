terraform {
  backend "s3" {
    bucket         = "launchpad-tf-state-123456789012-us-east-1"
    key            = "infra/0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60/terraform.tfstate"
    region         = "us-east-1"
    dynamodb_table = "launchpad-tf-locks-123456789012-us-east-1"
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
      Environment         = "infra-0193a6f2-ae258db0"
      InfraID             = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
      "launchpad:infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
      "launchpad:managed" = "true"
      ManagedBy           = "launchpad"
      Owner               = "unknown"
    }
  }
}

module "network" {
  source    = "../../modules/vm_network"
  name      = "infra-0193a6f2-ae258db0"
  region    = "us-east-1"
  scope     = "123456789012"
  cidr      = "10.0.0.0/16"
  databases = true
}

module "ecr" {
  source      = "../../modules/ecr"
  environment = "infra-0193a6f2-ae258db0"
}

module "identity" {
  source         = "../../modules/vm_identity"
  name           = "infra-0193a6f2-ae258db0"
  region         = "us-east-1"
  scope          = "123456789012"
  repository_arn = module.ecr.repository_arn
  db_secret_arns = [module.db_45a42029.secret_arn]
}

output "vpc_id" { value = module.network.network_id }
output "cluster_arn" { value = "arn:aws:ec2:us-east-1:123456789012:vpc/${module.network.network_id}" }
output "ecr_repository_url" { value = module.ecr.repository_url }

module "db_45a42029" {
  source                    = "../../modules/rds"
  environment               = "infra-0193a6f2-ae258db0"
  engine                    = "postgres"
  engine_version            = "16"
  instance_class            = "db.t3.micro"
  allocated_storage         = 20
  db_name                   = "orders"
  vpc_id                    = module.network.network_id
  private_subnet_ids        = module.network.data_subnet_ids
  app_security_group_id     = module.network.app_security_group_id
  final_snapshot_identifier = "lp-final-0193a6f2-7c4e-7d11-9a3b-000000000001"
  skip_final_snapshot       = false

  depends_on = [module.network]
}

output "db_45a42029_endpoint" { value = module.db_45a42029.endpoint }
output "db_45a42029_port" { value = module.db_45a42029.port }
output "db_45a42029_secret_arn" { value = module.db_45a42029.secret_arn }

module "build" {
  source             = "../../modules/build"
  environment        = "infra-0193a6f2-ae258db0"
  account_id         = "123456789012"
  ecr_repository_arn = module.ecr.repository_arn
}

output "build_project" { value = module.build.project_name }
output "build_source_bucket" { value = module.build.source_bucket }
output "build_log_group" { value = module.build.log_group_name }
