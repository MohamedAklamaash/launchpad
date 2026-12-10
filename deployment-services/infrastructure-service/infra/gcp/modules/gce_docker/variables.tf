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
  description = "Service account email the host runs as (launchpad-runtime)."
  type        = string
}

variable "zone_suffix" {
  description = "Zone inside the region (us-central1-b, europe-west1-b, asia-south1-b)."
  type        = string
  default     = "b"
}

variable "instance_size" {
  type    = string
  default = "e2-small"
}

variable "proxy_image" {
  type    = string
  default = "caddy:2.8.4"
}
