resource "google_artifact_registry_repository" "apps" {
  project       = var.scope
  location      = var.region
  repository_id = var.name
  format        = "DOCKER"
  description   = "Launchpad application images"
  labels        = var.labels
}
