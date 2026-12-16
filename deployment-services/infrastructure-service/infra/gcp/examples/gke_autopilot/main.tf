terraform {
  backend "gcs" {
    bucket = "lp-tfstate-9d9fb456a27a4091fdca"
    prefix = "infra/0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
  }
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.0, < 7.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.6, < 4.0"
    }
  }
}

provider "google" {
  project = "acme-shop-prod"
  region  = "us-central1"
}

module "network" {
  source = "../../modules/vpc"
  name   = "lp-b02f4af344f8"
  region = "us-central1"
  scope  = "acme-shop-prod"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  cidr = "10.0.0.0/16"
}

module "identity" {
  source = "../../modules/iam"
  name   = "lp-b02f4af344f8"
  region = "us-central1"
  scope  = "acme-shop-prod"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
}

module "secrets" {
  source = "../../modules/secrets"
  name   = "lp-b02f4af344f8"
  region = "us-central1"
  scope  = "acme-shop-prod"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
}

module "registry" {
  source = "../../modules/artifact_registry"
  name   = "lp-b02f4af344f8"
  region = "us-central1"
  scope  = "acme-shop-prod"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
}

module "build" {
  source = "../../modules/cloud_build"
  name   = "lp-b02f4af344f8"
  region = "us-central1"
  scope  = "acme-shop-prod"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  repository    = module.registry.repository_id
  builder_email = "launchpad-builder@acme-shop-prod.iam.gserviceaccount.com"
  source_bucket = "lp-build-9d9fb456a27a4091fdca"
}

module "compute" {
  source = "../../modules/gke_autopilot"
  name   = "lp-b02f4af344f8"
  region = "us-central1"
  scope  = "acme-shop-prod"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  network_id        = module.network.network_id
  subnet_id         = module.network.subnet_id
  workload_identity = module.identity.workload_identity
}

module "db_00000001" {
  source = "../../modules/cloud_sql"
  name   = "lp-643cafd56422"
  region = "us-central1"
  scope  = "acme-shop-prod"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  network_id                  = module.network.network_id
  secret_store_id             = module.secrets.secret_store_id
  engine                      = "postgres"
  engine_version              = "16"
  instance_class              = "db-f1-micro"
  db_name                     = "apppostgres"
  deletion_protection         = true
  private_services_connection = module.network.private_services_connection
  storage_gb                  = 20
}

module "db_00000002" {
  source = "../../modules/cloud_sql"
  name   = "lp-7fc92001c26e"
  region = "us-central1"
  scope  = "acme-shop-prod"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  network_id                  = module.network.network_id
  secret_store_id             = module.secrets.secret_store_id
  engine                      = "mysql"
  engine_version              = "8.0"
  instance_class              = "db-f1-micro"
  db_name                     = "appmysql"
  deletion_protection         = true
  private_services_connection = module.network.private_services_connection
  storage_gb                  = 20
}

module "db_00000003" {
  source = "../../modules/memorystore"
  name   = "lp-682840da195e"
  region = "us-central1"
  scope  = "acme-shop-prod"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  network_id                  = module.network.network_id
  secret_store_id             = module.secrets.secret_store_id
  engine                      = "redis"
  engine_version              = "7.2"
  instance_class              = "BASIC_M1"
  db_name                     = "appredis"
  private_services_connection = module.network.private_services_connection
}

output "vpc_id" { value = module.network.network_id }

output "cluster_arn" { value = module.compute.cluster_id }

output "alb_dns" { value = module.compute.endpoint }

output "ecr_repository_url" { value = module.registry.registry_url }

output "build_project" { value = module.build.build_project }

output "build_source_bucket" { value = module.build.build_source_bucket }

output "build_log_group" { value = module.build.build_log_group }

output "db_00000001_endpoint" { value = module.db_00000001.endpoint }

output "db_00000001_port" { value = module.db_00000001.port }

output "db_00000001_secret_arn" { value = module.db_00000001.secret_ref }

output "db_00000002_endpoint" { value = module.db_00000002.endpoint }

output "db_00000002_port" { value = module.db_00000002.port }

output "db_00000002_secret_arn" { value = module.db_00000002.secret_ref }

output "db_00000003_endpoint" { value = module.db_00000003.endpoint }

output "db_00000003_port" { value = module.db_00000003.port }

output "db_00000003_secret_arn" { value = module.db_00000003.secret_ref }
