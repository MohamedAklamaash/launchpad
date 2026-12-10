data "azurerm_resource_group" "scope" {
  name = var.scope
}

data "azurerm_client_config" "current" {}

resource "azurerm_kubernetes_cluster" "this" {
  name                      = var.name
  location                  = var.region
  resource_group_name       = data.azurerm_resource_group.scope.name
  dns_prefix                = var.name
  sku_tier                  = "Standard"
  oidc_issuer_enabled       = true
  workload_identity_enabled = true
  local_account_disabled    = true
  tags                      = var.labels

  # Entra ID only: no static client-certificate kubeconfig, and the API server accepts the
  # short-lived AAD bearer infrastructure-service brokers (azure/cluster_access.py).
  azure_active_directory_role_based_access_control {
    azure_rbac_enabled = true
    tenant_id          = data.azurerm_client_config.current.tenant_id
  }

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
