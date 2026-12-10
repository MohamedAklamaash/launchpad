variable "name" {
  description = "Launchpad resource name for this infrastructure (lp-<hash of the full infra id>)."
  type        = string
}

variable "region" {
  type = string
}

variable "scope" {
  description = "AWS account id (the provider block already targets it; recorded for the vocabulary)."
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
  description = "Instance profile name the host runs as."
  type        = string
}

variable "instance_size" {
  type    = string
  default = "t3.small"
}

variable "proxy_image" {
  type    = string
  default = "caddy:2.8.4"
}
