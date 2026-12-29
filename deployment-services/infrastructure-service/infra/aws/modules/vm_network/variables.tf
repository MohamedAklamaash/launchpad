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

variable "cidr" {
  type    = string
  default = "10.0.0.0/16"
}

variable "databases" {
  description = "Create the data subnets and the database client security group (managed databases, docs/EC2_DATABASES.md)."
  type        = bool
  default     = false
}
