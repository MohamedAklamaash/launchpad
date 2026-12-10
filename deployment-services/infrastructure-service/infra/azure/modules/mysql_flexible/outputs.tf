output "endpoint" {
  value = azurerm_mysql_flexible_server.this.fqdn
}

output "port" {
  value = 3306
}

output "secret_ref" {
  value = azurerm_key_vault_secret.credentials.versionless_id
}
