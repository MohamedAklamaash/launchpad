output "cluster_id" {
  value = azurerm_kubernetes_cluster.this.id
}

output "cluster_name" {
  value = azurerm_kubernetes_cluster.this.name
}

output "cluster_endpoint" {
  value = azurerm_kubernetes_cluster.this.fqdn
}

output "endpoint" {
  description = "FQDN of the static IP the app-routing ingress controller's LoadBalancer service is pinned to."
  value       = azurerm_public_ip.ingress.fqdn
}

output "ingress_ip_id" {
  value = azurerm_public_ip.ingress.id
}
