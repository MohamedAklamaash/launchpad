output "secret_store_id" {
  description = "Secret Manager has no vault resource: the store is the project, and databases write their own secrets into it."
  value       = local.store
}
