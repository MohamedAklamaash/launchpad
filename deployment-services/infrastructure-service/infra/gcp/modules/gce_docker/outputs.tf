output "cluster_id" {
  description = "projects/<project>/zones/<zone>/instances/<name>"
  value       = google_compute_instance.host.id
}

output "endpoint" {
  description = "Static external IP of the host."
  value       = google_compute_address.host.address
}
