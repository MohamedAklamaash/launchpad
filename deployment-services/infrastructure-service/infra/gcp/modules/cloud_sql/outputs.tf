output "endpoint" {
  value = google_sql_database_instance.this.private_ip_address
}

output "port" {
  value = local.ports[var.engine]
}

output "secret_ref" {
  value = "${google_secret_manager_secret.credentials.id}/versions/latest"
}
