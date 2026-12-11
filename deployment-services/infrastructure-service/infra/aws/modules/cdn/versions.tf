terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">=5.13,<6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">=3.6,<4.0"
    }
  }
}
