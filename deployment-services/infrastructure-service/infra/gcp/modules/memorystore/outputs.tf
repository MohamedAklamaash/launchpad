output "endpoint" {
  value = google_redis_instance.this.host
}

output "port" {
  value = google_redis_instance.this.port
}

output "secret_ref" {
  value = "${google_secret_manager_secret.credentials.id}/versions/latest"
}
