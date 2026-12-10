variable "name" {
  description = "Launchpad resource name for this infrastructure (lp-<hash of the full infra id>)."
  type        = string
}

variable "region" {
  type = string
}

variable "scope" {
  description = "Resource group the onboarding script scoped the service principal to. Terraform reads it, never creates it."
  type        = string
}

variable "labels" {
  type    = map(string)
  default = {}
}

variable "tenant_id" {
  type = string
}

variable "reader_principal_id" {
  description = "Principal that may read secrets (the workload identity)."
  type        = string
}
