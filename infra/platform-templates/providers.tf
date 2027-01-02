provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      ManagedBy = "terraform"
      Component = "platform-templates"
    }
  }
}

data "aws_caller_identity" "current" {}

data "aws_region" "current" {}
