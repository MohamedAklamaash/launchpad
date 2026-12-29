variable "name" {
  description = "Launchpad resource name for this infrastructure (the environment name)."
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

variable "repository_arn" {
  description = "The infrastructure's ECR repository; the only one the instances may pull from."
  type        = string
}

variable "db_secret_arns" {
  description = "Secrets Manager ARNs of this infrastructure's managed databases; the only secrets the instances may read."
  type        = list(string)
  default     = []
}
