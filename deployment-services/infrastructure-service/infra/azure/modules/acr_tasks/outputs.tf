output "build_project" {
  description = "The registry whose ACR Tasks runs build this infrastructure's images."
  value       = var.registry_id
}

output "build_source_bucket" {
  description = "Sources go to the registry's managed upload storage (listBuildSourceUploadUrl)."
  value       = var.registry_url
}

output "build_log_group" {
  value = "${var.registry_id}/runs"
}
