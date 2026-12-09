terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Estado local FUERA del repo: Documents\aws-incident-agent-state
  backend "local" {
    path = "../../../aws-incident-agent-state/bootstrap.tfstate"
  }
}

provider "aws" {
  region  = var.region
  profile = "incident-agent"

  default_tags {
    tags = {
      Project   = "aws-incident-agent"
      ManagedBy = "terraform"
      Stack     = "bootstrap"
    }
  }
}