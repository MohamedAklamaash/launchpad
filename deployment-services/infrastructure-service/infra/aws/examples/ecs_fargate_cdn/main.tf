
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
      Environment         = "infra-11111111-c6426b96"
      InfraID             = "11111111-2222-3333-4444-555555555555"
      "launchpad:infra"   = "11111111-2222-3333-4444-555555555555"
      "launchpad:managed" = "true"
      ManagedBy           = "launchpad"
      Owner               = "user-1"
    }
  }
}

module "vpc" {
  source             = "../../modules/vpc"
  environment        = "infra-11111111-c6426b96"
  vpc_cidr           = "10.0.0.0/16"
  alb_public_ingress = false
}

module "iam" {
  source         = "../../modules/iam"
  environment    = "infra-11111111-c6426b96"
  db_secret_arns = []
}

module "ecs" {
  source             = "../../modules/ecs"
  environment        = "infra-11111111-c6426b96"
  vpc_id             = module.vpc.vpc_id
  private_subnet_ids = module.vpc.private_subnet_ids

  depends_on = [module.vpc]
}

module "alb" {
  source                = "../../modules/alb"
  environment           = "infra-11111111-c6426b96"
  vpc_id                = module.vpc.vpc_id
  public_subnet_ids     = module.vpc.public_subnet_ids
  alb_security_group_id = module.vpc.alb_security_group_id

  depends_on = [module.vpc]
}

module "ecr" {
  source      = "../../modules/ecr"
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

module "cdn" {
  source                = "../../modules/cdn"
  environment           = "infra-11111111-c6426b96"
  alb_dns               = module.alb.alb_dns
  alb_security_group_id = module.vpc.alb_security_group_id
}

output "app_domain" { value = module.cdn.domain_name }
output "cdn_distribution_id" { value = module.cdn.distribution_id }
output "origin_verify_header" {
  value     = module.cdn.origin_verify_header
  sensitive = true
}
