output "endpoint" {
  value = azurerm_redis_cache.this.hostname
}

output "port" {
  value = azurerm_redis_cache.this.ssl_port
}

output "secret_ref" {
  value = azurerm_key_vault_secret.credentials.versionless_id
}
