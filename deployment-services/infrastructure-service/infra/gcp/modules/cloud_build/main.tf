resource "google_artifact_registry_repository_iam_member" "builder_push" {
  project    = var.scope
  location   = var.region
  repository = var.repository
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${var.builder_email}"
}
