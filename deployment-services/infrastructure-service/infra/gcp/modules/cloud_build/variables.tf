variable "name" {
  description = "Launchpad resource name for this infrastructure (lp-<hash of the full infra id>)."
  type        = string
}

variable "region" {
  type = string
}

variable "scope" {
  description = "GCP project id every resource lives in."
  type        = string
}

variable "labels" {
  type    = map(string)
  default = {}
}

variable "repository" {
  description = "Artifact Registry repository id the builder pushes to (module.registry.repository_id)."
  type        = string
}

variable "builder_email" {
  description = "launchpad-builder, the service account Cloud Build runs as (created by the onboarding script)."
  type        = string
}

variable "source_bucket" {
  description = "The build source bucket the onboarding script created (lp-build-<hash of the project id>)."
  type        = string
}
