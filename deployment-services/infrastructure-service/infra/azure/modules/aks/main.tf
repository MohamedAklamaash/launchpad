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

# The cluster's own identity runs nodes in the workloads subnet and binds the ingress static IP, both
# in this resource group: Network Contributor there. Its kubelet pulls app images from the registry in
# the same group: AcrPull. These are the only two roles Launchpad's role-assignment condition allows.
resource "azurerm_role_assignment" "cluster_network" {
  scope                = data.azurerm_resource_group.scope.id
  role_definition_name = "Network Contributor"
  principal_id         = azurerm_kubernetes_cluster.this.identity[0].principal_id
}

resource "azurerm_role_assignment" "kubelet_pull" {
  scope                = data.azurerm_resource_group.scope.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_kubernetes_cluster.this.kubelet_identity[0].object_id
}
