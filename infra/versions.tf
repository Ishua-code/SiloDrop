terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = "ap-south-1"

  # Every resource Terraform creates gets these tags, so it is easy to see in the
  # console what came from code and what was clicked by hand.
  default_tags {
    tags = {
      Project   = "silodrop"
      ManagedBy = "terraform"
    }
  }
}
