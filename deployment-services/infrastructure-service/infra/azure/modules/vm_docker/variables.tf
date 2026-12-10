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

variable "network_id" {
  type = string
}

variable "subnet_id" {
  type = string
}

variable "workload_identity" {
  description = "Resource id of the user-assigned identity the host runs as."
  type        = string
}

variable "instance_size" {
  type    = string
  default = "Standard_B2s"
}

variable "proxy_image" {
  type    = string
  default = "caddy:2.8.4"
}
