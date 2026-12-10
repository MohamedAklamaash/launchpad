output "workload_identity" {
  description = "Resource id of the user-assigned identity workloads run as."
  value       = azurerm_user_assigned_identity.workloads.id
}

output "workload_principal_id" {
  value = azurerm_user_assigned_identity.workloads.principal_id
}

output "workload_client_id" {
  value = azurerm_user_assigned_identity.workloads.client_id
}
