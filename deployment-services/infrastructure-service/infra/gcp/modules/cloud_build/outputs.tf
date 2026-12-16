output "build_project" {
  description = "Where builds are created: the Cloud Build location of this infrastructure."
  value       = "projects/${var.scope}/locations/${var.region}"
}

output "build_source_bucket" {
  value = var.source_bucket
}

output "build_log_group" {
  description = "Builds log to Cloud Logging (resource.type=build)."
  value       = "projects/${var.scope}/logs/cloudbuild"
}
