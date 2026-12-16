variable "name" {
  description = "Launchpad resource name for this infrastructure (lp-<hash of the full infra id>)."
  type        = string
}

variable "region" {
  type = string
}

variable "scope" {
  description = "Resource group every resource lives in."
  type        = string
}

variable "labels" {
  type    = map(string)
  default = {}
}

variable "registry_id" {
  description = "The infrastructure's container registry (module.registry.registry_id)."
  type        = string
}

variable "registry_url" {
  type = string
}
