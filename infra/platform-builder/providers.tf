provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      ManagedBy = "terraform"
      Component = "platform-builder"
    }
  }
}

data "aws_caller_identity" "current" {}

data "aws_region" "current" {}
