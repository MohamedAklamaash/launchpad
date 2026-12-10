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

variable "cidr" {
  description = "Primary range of the workload subnet."
  type        = string
  default     = "10.0.0.0/20"
}

variable "pods_cidr" {
  type    = string
  default = "10.4.0.0/14"
}

variable "services_cidr" {
  type    = string
  default = "10.8.0.0/20"
}
