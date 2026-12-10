output "workload_identity" {
  description = "Email of the service account workloads run as."
  value       = data.google_service_account.runtime.email
}
