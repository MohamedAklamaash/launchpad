output "cluster_id" {
  value = azurerm_container_app_environment.this.id
}

output "endpoint" {
  description = "Default domain of the environment; each app is <app>.<default_domain>."
  value       = azurerm_container_app_environment.this.default_domain
}
