locals {
  access  = jsondecode(file("${path.module}/../config/access_model.json"))
  tables  = jsondecode(file("${path.module}/modules/catalog/tables.json"))
  layers  = ["bronze", "silver", "gold", "sandbox"]
}

module "storage" {
  source                = "./modules/storage"
  environment           = var.environment
  layers                = local.layers
  bronze_retention_days = var.bronze_retention_days
  archive_expiry_days   = var.archive_expiry_days
  sandbox_ttl_days      = var.sandbox_ttl_days
}

module "control" {
  source      = "./modules/control"
  environment = var.environment
}

module "catalog" {
  source      = "./modules/catalog"
  environment = var.environment
  tables      = local.tables
  buckets     = module.storage.bucket_names
}

module "iam" {
  source                 = "./modules/iam"
  environment            = var.environment
  access                 = local.access
  buckets                = module.storage.bucket_arns
  trusted_principal_arns = var.trusted_principal_arns
}

resource "aws_ecr_repository" "pipeline" {
  name                 = "clinic-pipeline"
  image_tag_mutability = "IMMUTABLE" # images are tagged with the commit id

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "KMS"
  }
}

resource "aws_cloudwatch_log_group" "pipeline" {
  name              = "/clinic/${var.environment}/pipeline"
  retention_in_days = 14
}

resource "aws_ecs_cluster" "pipeline" {
  name = "clinic-${var.environment}"

  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}
