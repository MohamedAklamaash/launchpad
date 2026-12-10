data "azurerm_resource_group" "scope" {
  name = var.scope
}

resource "azurerm_kubernetes_cluster" "this" {
  name                      = var.name
  location                  = var.region
  resource_group_name       = data.azurerm_resource_group.scope.name
  dns_prefix                = var.name
  sku_tier                  = "Standard"
  oidc_issuer_enabled       = true
  workload_identity_enabled = true
  tags                      = var.labels

  default_node_pool {
    name                 = "system"
    vm_size              = var.node_vm_size
    vnet_subnet_id       = var.subnet_id
    auto_scaling_enabled = true
    min_count            = 1
    max_count            = 3
  }

  identity {
    type = "SystemAssigned"
  }

  network_profile {
    network_plugin      = "azure"
    network_plugin_mode = "overlay"
    load_balancer_sku   = "standard"
  }

  web_app_routing {
    dns_zone_ids = []
  }
}

resource "azurerm_public_ip" "ingress" {
  name                = "${var.name}-ingress"
  location            = var.region
  resource_group_name = data.azurerm_resource_group.scope.name
  allocation_method   = "Static"
  sku                 = "Standard"
  domain_name_label   = var.name
  tags                = var.labels
}
