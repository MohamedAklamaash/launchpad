data "azurerm_resource_group" "scope" {
  name = var.scope
}

resource "azurerm_container_registry" "this" {
  name                = replace(var.name, "-", "")
  location            = var.region
  resource_group_name = data.azurerm_resource_group.scope.name
  sku                 = "Standard"
  admin_enabled       = false
  tags                = var.labels
}

resource "azurerm_role_assignment" "pull" {
  scope                = azurerm_container_registry.this.id
  role_definition_name = "AcrPull"
  principal_id         = var.pull_principal_id
}
