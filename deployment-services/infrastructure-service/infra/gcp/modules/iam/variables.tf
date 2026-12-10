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

variable "runtime_account_id" {
  description = "Service account the onboarding script created for workloads (policy.json service_accounts.runtime)."
  type        = string
  default     = "launchpad-runtime"
}
