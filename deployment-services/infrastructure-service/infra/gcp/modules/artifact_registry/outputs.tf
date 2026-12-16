output "registry_url" {
  value = "${var.region}-docker.pkg.dev/${var.scope}/${google_artifact_registry_repository.apps.repository_id}"
}

output "repository_id" {
  value = google_artifact_registry_repository.apps.repository_id
}
