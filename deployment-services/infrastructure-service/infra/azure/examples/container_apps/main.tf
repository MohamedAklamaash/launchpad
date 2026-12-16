terraform {
  backend "azurerm" {
    resource_group_name  = "launchpad-acme"
    storage_account_name = "lptfdfdaf585b84467325517"
    container_name       = "tfstate"
    key                  = "infra/0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60.tfstate"
    use_azuread_auth     = true
  }
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = ">= 4.0, < 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.6, < 4.0"
    }
    tls = {
      source  = "hashicorp/tls"
      version = ">= 4.0, < 5.0"
    }
  }
}

provider "azurerm" {
  subscription_id                 = "6f1c2a9e-3b7d-4e58-9c1a-2d4b6e8f0a13"
  tenant_id                       = "0a4e9c7b-1d2f-4a6b-8e3c-5f7d9b1a2c4e"
  resource_provider_registrations = "none"
  features {
    key_vault {
      purge_soft_delete_on_destroy    = false
      recover_soft_deleted_key_vaults = false
    }
    log_analytics_workspace {
      permanently_delete_on_destroy = true
    }
  }
}

module "network" {
  source = "../../modules/vnet"
  name   = "lp-b02f4af344f8"
  region = "westeurope"
  scope  = "launchpad-acme"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  cidr = "10.0.0.0/16"
}

module "identity" {
  source = "../../modules/identity"
  name   = "lp-b02f4af344f8"
  region = "westeurope"
  scope  = "launchpad-acme"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
}

module "secrets" {
  source = "../../modules/keyvault"
  name   = "lp-b02f4af344f8"
  region = "westeurope"
  scope  = "launchpad-acme"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  tenant_id           = "0a4e9c7b-1d2f-4a6b-8e3c-5f7d9b1a2c4e"
  reader_principal_id = module.identity.workload_principal_id
}

module "registry" {
  source = "../../modules/acr"
  name   = "lp-b02f4af344f8"
  region = "westeurope"
  scope  = "launchpad-acme"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  pull_principal_id = module.identity.workload_principal_id
}

module "build" {
  source = "../../modules/acr_tasks"
  name   = "lp-b02f4af344f8"
  region = "westeurope"
  scope  = "launchpad-acme"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  registry_id  = module.registry.registry_id
  registry_url = module.registry.registry_url
}

module "compute" {
  source = "../../modules/container_apps"
  name   = "lp-b02f4af344f8"
  region = "westeurope"
  scope  = "launchpad-acme"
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
  source = "../../modules/postgres_flexible"
  name   = "lp-643cafd56422"
  region = "westeurope"
  scope  = "launchpad-acme"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  network_id      = module.network.network_id
  secret_store_id = module.secrets.secret_store_id
  engine          = "postgres"
  engine_version  = "16"
  instance_class  = "B_Standard_B1ms"
  db_name         = "apppostgres"
  subnet_id       = module.network.database_subnet_ids["postgres"]
  storage_gb      = 20
}

module "db_00000002" {
  source = "../../modules/mysql_flexible"
  name   = "lp-7fc92001c26e"
  region = "westeurope"
  scope  = "launchpad-acme"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  network_id      = module.network.network_id
  secret_store_id = module.secrets.secret_store_id
  engine          = "mysql"
  engine_version  = "8.0.21"
  instance_class  = "B_Standard_B1ms"
  db_name         = "appmysql"
  subnet_id       = module.network.database_subnet_ids["mysql"]
  storage_gb      = 20
}

module "db_00000003" {
  source = "../../modules/redis_cache"
  name   = "lp-682840da195e"
  region = "westeurope"
  scope  = "launchpad-acme"
  labels = {
    "managed-by"        = "launchpad"
    "launchpad-infra"   = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    "launchpad-managed" = "true"
  }
  network_id      = module.network.network_id
  secret_store_id = module.secrets.secret_store_id
  engine          = "redis"
  engine_version  = "6"
  instance_class  = "C0"
  db_name         = "appredis"
  subnet_id       = module.network.database_subnet_ids["redis"]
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
