locals {
  storage_tiers_mb = [32768, 65536, 131072, 262144, 524288, 1048576, 2097152, 4193280, 4194304, 8388608, 16777216, 33553408]
  storage_mb       = [for mb in local.storage_tiers_mb : mb if mb >= var.storage_gb * 1024][0]
}

data "azurerm_resource_group" "scope" {
  name = var.scope
}

resource "random_password" "admin" {
  length  = 32
  special = false
}

resource "azurerm_private_dns_zone" "this" {
  name                = "${var.name}.private.postgres.database.azure.com"
  resource_group_name = data.azurerm_resource_group.scope.name
  tags                = var.labels
}

resource "azurerm_private_dns_zone_virtual_network_link" "this" {
  name                  = "${var.name}-link"
  private_dns_zone_name = azurerm_private_dns_zone.this.name
  resource_group_name   = data.azurerm_resource_group.scope.name
  virtual_network_id    = var.network_id
  tags                  = var.labels
}

resource "azurerm_postgresql_flexible_server" "this" {
  name                          = var.name
  location                      = var.region
  resource_group_name           = data.azurerm_resource_group.scope.name
  version                       = var.engine_version
  sku_name                      = var.instance_class
  delegated_subnet_id           = var.subnet_id
  private_dns_zone_id           = azurerm_private_dns_zone.this.id
  administrator_login           = "launchpad"
  administrator_password        = random_password.admin.result
  backup_retention_days         = 7
  tags                          = var.labels
  storage_mb                    = local.storage_mb
  public_network_access_enabled = false

  depends_on = [azurerm_private_dns_zone_virtual_network_link.this]

  lifecycle {
    ignore_changes = [zone]
  }
}

resource "azurerm_postgresql_flexible_server_database" "this" {
  name      = var.db_name
  server_id = azurerm_postgresql_flexible_server.this.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

resource "azurerm_key_vault_secret" "credentials" {
  name         = "${var.name}-credentials"
  key_vault_id = var.secret_store_id
  value = jsonencode({
    engine   = var.engine
    host     = azurerm_postgresql_flexible_server.this.fqdn
    port     = 5432
    username = "launchpad"
    password = random_password.admin.result
    dbname   = var.db_name
  })
  tags = var.labels
}
