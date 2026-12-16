# Images build in the customer's project with Cloud Build, running as launchpad-builder. The onboarding
# script creates that service account, its log-writer role and the source bucket (Launchpad's deployer
# cannot create service accounts or buckets); this module only lets the builder push to this
# infrastructure's repository, and to no other one.
resource "google_artifact_registry_repository_iam_member" "builder_push" {
  project    = var.scope
  location   = var.region
  repository = var.repository
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${var.builder_email}"
}
