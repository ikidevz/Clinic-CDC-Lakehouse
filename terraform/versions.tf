terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.60"
    }
  }

  # Remote state for real AWS (uncomment and fill in; the emulator can use local state):
  # backend "s3" {
  #   bucket         = "<org>-tfstate"
  #   key            = "clinic-cdc-lakehouse/<env>/terraform.tfstate"
  #   region         = "us-east-1"
  #   dynamodb_table = "<org>-tfstate-lock"
  #   encrypt        = true
  # }
}
