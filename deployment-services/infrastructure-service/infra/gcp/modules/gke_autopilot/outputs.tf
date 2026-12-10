output "cluster_id" {
  value = google_container_cluster.this.id
}

output "cluster_name" {
  value = google_container_cluster.this.name
}

output "cluster_endpoint" {
  value = google_container_cluster.this.endpoint
}

output "endpoint" {
  description = "Static IP the GKE Ingress binds to (kubernetes.io/ingress.global-static-ip-name = ingress_address_name)."
  value       = google_compute_global_address.ingress.address
}

output "ingress_address_name" {
  value = google_compute_global_address.ingress.name
}
