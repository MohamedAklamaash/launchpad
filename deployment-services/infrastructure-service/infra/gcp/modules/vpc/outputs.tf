output "network_id" {
  value = google_compute_network.this.id
}

output "subnet_id" {
  value = google_compute_subnetwork.workloads.id
}

output "private_services_connection" {
  description = "Databases depend on this so they get a private IP inside the VPC."
  value       = google_service_networking_connection.private_services.id
}
