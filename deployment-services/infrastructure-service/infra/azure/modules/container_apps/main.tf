data "azurerm_resource_group" "scope" {
  name = var.scope
}

resource "azurerm_log_analytics_workspace" "this" {
  name                = "${var.name}-logs"
  location            = var.region
  resource_group_name = data.azurerm_resource_group.scope.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = var.labels
}

resource "azurerm_container_app_environment" "this" {
  name                       = "${var.name}-env"
  location                   = var.region
  resource_group_name        = data.azurerm_resource_group.scope.name
  log_analytics_workspace_id = azurerm_log_analytics_workspace.this.id
  infrastructure_subnet_id   = var.subnet_id
  tags                       = var.labels
}
