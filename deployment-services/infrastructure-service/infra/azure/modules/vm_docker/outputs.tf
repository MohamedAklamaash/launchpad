output "cluster_id" {
  description = "ARM id of the virtual machine."
  value       = azurerm_linux_virtual_machine.host.id
}

output "endpoint" {
  description = "FQDN of the host's static public IP (<name>-host.<region>.cloudapp.azure.com)."
  value       = azurerm_public_ip.host.fqdn
}
