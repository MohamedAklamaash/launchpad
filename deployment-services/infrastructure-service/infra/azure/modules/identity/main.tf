data "azurerm_resource_group" "scope" {
  name = var.scope
}

resource "azurerm_user_assigned_identity" "workloads" {
  name                = "${var.name}-workloads"
  location            = var.region
  resource_group_name = data.azurerm_resource_group.scope.name
  tags                = var.labels
}
