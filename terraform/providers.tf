# With emulator_endpoint set, every service points at the one Floci endpoint and dummy credentials are used.
# With emulator_endpoint = "" the provider talks to real AWS through the default credential chain.
locals {
  use_emulator = var.emulator_endpoint != ""
  endpoint     = local.use_emulator ? var.emulator_endpoint : null
}

provider "aws" {
  region                      = var.aws_region
  access_key                  = local.use_emulator ? "test" : null
  secret_key                  = local.use_emulator ? "test" : null
  s3_use_path_style           = local.use_emulator
  skip_credentials_validation = local.use_emulator
  skip_metadata_api_check     = local.use_emulator
  skip_requesting_account_id  = local.use_emulator

  default_tags {
    tags = {
      Project     = "clinic-cdc-lakehouse"
      Environment = var.environment
      ManagedBy   = "terraform"
      Repository  = "clinic-cdc-lakehouse"
    }
  }

  endpoints {
    s3             = local.endpoint
    dynamodb       = local.endpoint
    kms            = local.endpoint
    iam            = local.endpoint
    sts            = local.endpoint
    glue           = local.endpoint
    athena         = local.endpoint
    ecr            = local.endpoint
    ecs            = local.endpoint
    cloudwatchlogs = local.endpoint
  }
}
