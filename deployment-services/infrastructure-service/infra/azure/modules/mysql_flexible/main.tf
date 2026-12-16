data "azurerm_resource_group" "scope" {
  name = var.scope
}

resource "random_password" "admin" {
  length  = 32
  special = false
}

resource "azurerm_private_dns_zone" "this" {
  name                = "${var.name}.private.mysql.database.azure.com"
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

resource "azurerm_mysql_flexible_server" "this" {
  name                   = var.name
  location               = var.region
  resource_group_name    = data.azurerm_resource_group.scope.name
  version                = var.engine_version
  sku_name               = var.instance_class
  delegated_subnet_id    = var.subnet_id
  private_dns_zone_id    = azurerm_private_dns_zone.this.id
  administrator_login    = "launchpad"
  administrator_password = random_password.admin.result
  backup_retention_days  = 7
  tags                   = var.labels

  storage {
    size_gb = var.storage_gb
  }

  depends_on = [azurerm_private_dns_zone_virtual_network_link.this]

  lifecycle {
    ignore_changes = [zone]
  }
}

resource "azurerm_mysql_flexible_database" "this" {
  name                = var.db_name
  resource_group_name = data.azurerm_resource_group.scope.name
  server_name         = azurerm_mysql_flexible_server.this.name
  charset             = "utf8mb4"
  collation           = "utf8mb4_unicode_ci"
}

resource "azurerm_key_vault_secret" "credentials" {
  name         = "${var.name}-credentials"
  key_vault_id = var.secret_store_id
  value = jsonencode({
    engine   = var.engine
    host     = azurerm_mysql_flexible_server.this.fqdn
    port     = 3306
    username = "launchpad"
    password = random_password.admin.result
    dbname   = var.db_name
  })
  tags = var.labels
}
