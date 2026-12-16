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
      version = ">= 5.13, < 6.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"
  default_tags {
    tags = {
      "ManagedBy"         = "launchpad"
      "InfraID"           = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
      "launchpad:infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
      "launchpad:managed" = "true"
    }
  }
}

module "network" {
  source = "../../modules/vm_network"
  name   = "lp-b02f4af344f8"
  region = "us-east-1"
  scope  = "123456789012"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad:infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad:managed" = "true"
  }
  cidr = "10.0.0.0/16"
}

module "identity" {
  source = "../../modules/vm_identity"
  name   = "lp-b02f4af344f8"
  region = "us-east-1"
  scope  = "123456789012"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad:infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad:managed" = "true"
  }
}

module "registry" {
  source = "../../modules/vm_registry"
  name   = "lp-b02f4af344f8"
  region = "us-east-1"
  scope  = "123456789012"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad:infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad:managed" = "true"
  }
}

module "compute" {
  source = "../../modules/ec2_docker"
  name   = "lp-b02f4af344f8"
  region = "us-east-1"
  scope  = "123456789012"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad:infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad:managed" = "true"
  }
  network_id        = module.network.network_id
  subnet_id         = module.network.subnet_id
  workload_identity = module.identity.workload_identity
}

output "vpc_id" { value = module.network.network_id }

output "cluster_arn" { value = module.compute.cluster_id }

output "alb_dns" { value = module.compute.endpoint }

output "ecr_repository_url" { value = module.registry.registry_url }
