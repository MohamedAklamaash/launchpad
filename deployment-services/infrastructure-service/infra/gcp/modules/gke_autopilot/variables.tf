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

variable "network_id" {
  type = string
}

variable "subnet_id" {
  type = string
}

variable "workload_identity" {
  description = "Service account email workloads (and Autopilot nodes) run as."
  type        = string
}
