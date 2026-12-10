output "cluster_id" {
  description = "Cloud Run has no cluster: services are created per app by the runtime in this location."
  value       = local.location
}

output "endpoint" {
  description = "Each Cloud Run service gets its own run.app URL from the runtime; there is no shared edge."
  value       = null
}

output "egress_subnet" {
  description = "Subnet Cloud Run services use for Direct VPC egress to reach databases."
  value       = data.google_compute_subnetwork.egress.self_link
}
