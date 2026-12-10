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
