data "azurerm_resource_group" "scope" {
  name = var.scope
}

data "azurerm_client_config" "current" {}

resource "azurerm_key_vault" "this" {
  name                       = "${var.name}-kv"
  location                   = var.region
  resource_group_name        = data.azurerm_resource_group.scope.name
  tenant_id                  = var.tenant_id
  sku_name                   = "standard"
  purge_protection_enabled   = false
  soft_delete_retention_days = 7
  tags                       = var.labels

  access_policy {
    tenant_id          = var.tenant_id
    object_id          = data.azurerm_client_config.current.object_id
    secret_permissions = ["Get", "List", "Set", "Delete", "Purge", "Recover"]
  }

  access_policy {
    tenant_id          = var.tenant_id
    object_id          = var.reader_principal_id
    secret_permissions = ["Get", "List"]
  }
}
