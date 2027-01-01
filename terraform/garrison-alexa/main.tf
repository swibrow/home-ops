terraform {
  required_version = ">= 1.10"

  backend "s3" {
    bucket       = "swibrow-pitower-tf-state"
    key          = "garrison-alexa.tfstate"
    region       = "eu-central-2"
    use_lockfile = true
    encrypt      = true
  }

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.0"
    }
  }
}

provider "aws" {
  region = "eu-west-1"
}
