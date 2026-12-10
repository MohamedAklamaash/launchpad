output "network_id" {
  value = azurerm_virtual_network.this.id
}

output "subnet_id" {
  description = "Workload subnet (/23): AKS nodes or the Container Apps environment."
  value       = azurerm_subnet.workloads.id
}

output "database_subnet_ids" {
  description = "Delegated subnet per engine; Redis uses a private endpoint in the endpoints subnet."
  value = {
    postgres = azurerm_subnet.postgres.id
    mysql    = azurerm_subnet.mysql.id
    redis    = azurerm_subnet.endpoints.id
  }
}
