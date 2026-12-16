locals {
  skus = {
    C0 = { family = "C", capacity = 0, sku = "Basic" }
    C1 = { family = "C", capacity = 1, sku = "Standard" }
  }
}

data "azurerm_resource_group" "scope" {
  name = var.scope
}

resource "azurerm_redis_cache" "this" {
  name                          = var.name
  location                      = var.region
  resource_group_name           = data.azurerm_resource_group.scope.name
  capacity                      = local.skus[var.instance_class].capacity
  family                        = local.skus[var.instance_class].family
  sku_name                      = local.skus[var.instance_class].sku
  redis_version                 = var.engine_version
  minimum_tls_version           = "1.2"
  non_ssl_port_enabled          = false
  public_network_access_enabled = false
  tags                          = var.labels
}

resource "azurerm_private_dns_zone" "this" {
  name                = "privatelink.redis.cache.windows.net"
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

resource "azurerm_private_endpoint" "this" {
  name                = "${var.name}-pe"
  location            = var.region
  resource_group_name = data.azurerm_resource_group.scope.name
  subnet_id           = var.subnet_id
  tags                = var.labels

  private_service_connection {
    name                           = "${var.name}-psc"
    private_connection_resource_id = azurerm_redis_cache.this.id
    subresource_names              = ["redisCache"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "redis"
    private_dns_zone_ids = [azurerm_private_dns_zone.this.id]
  }
}

resource "azurerm_key_vault_secret" "credentials" {
  name         = "${var.name}-credentials"
  key_vault_id = var.secret_store_id
  value = jsonencode({
    engine   = "redis"
    host     = azurerm_redis_cache.this.hostname
    port     = azurerm_redis_cache.this.ssl_port
    password = azurerm_redis_cache.this.primary_access_key
    tls      = true
  })
  tags = var.labels
}
