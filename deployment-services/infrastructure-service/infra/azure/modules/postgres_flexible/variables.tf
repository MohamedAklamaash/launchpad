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
  description = "Delegated subnet for this engine (vnet.database_subnet_ids[engine])."
  type        = string
}

variable "secret_store_id" {
  description = "Key Vault the connection secret is written to."
  type        = string
}

variable "engine" {
  type = string
}

variable "engine_version" {
  type = string
}

variable "instance_class" {
  type = string
}

variable "db_name" {
  type = string
}

variable "storage_gb" {
  type    = number
  default = 32
}
