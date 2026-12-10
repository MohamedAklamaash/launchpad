output "endpoint" {
  value = azurerm_postgresql_flexible_server.this.fqdn
}

output "port" {
  value = 5432
}

output "secret_ref" {
  value = azurerm_key_vault_secret.credentials.versionless_id
}
