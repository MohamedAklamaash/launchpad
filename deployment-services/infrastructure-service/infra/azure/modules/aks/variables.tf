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
  description = "Resource id of the user-assigned identity workloads run as."
  type        = string
}

variable "node_vm_size" {
  type    = string
  default = "Standard_D2s_v5"
}
