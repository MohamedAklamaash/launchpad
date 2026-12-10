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

variable "private_services_connection" {
  description = "Id of the VPC's private services connection; the database waits for it."
  type        = string
}

variable "secret_store_id" {
  type = string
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
  default = 20
}

variable "deletion_protection" {
  type    = bool
  default = true
}
