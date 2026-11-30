variable "environment" {
  type        = string
  description = "Environment suffix used in every role name."
}

variable "access" {
  type        = any
  description = "Declared access model (config/access_model.json): role -> layer -> level."
}

variable "buckets" {
  type        = map(string)
  description = "Layer -> bucket ARN."
}

variable "trusted_principal_arns" {
  type        = list(string)
  description = "Principals allowed to assume the roles (never a wildcard)."
}

# Roles and policies are generated from config/access_model.json, the same file the lint (rule M6) reads, so the declared
# model and the deployed policies cannot drift. Levels: none | read | read_write | admin | own | approved_tools.
locals {
  roles = var.access.roles
  layer_actions = {
    read       = ["s3:GetObject", "s3:ListBucket"]
    read_write = ["s3:GetObject", "s3:ListBucket", "s3:PutObject", "s3:DeleteObject"]
    admin      = ["s3:*"]
    own        = ["s3:GetObject", "s3:ListBucket", "s3:PutObject", "s3:DeleteObject"]
  }
  statements = {
    for role, levels in local.roles : role => [
      for layer, level in levels : {
        Effect   = "Allow"
        Action   = local.layer_actions[level]
        Resource = [var.buckets[layer], "${var.buckets[layer]}/*"]
      } if contains(keys(local.layer_actions), level) && contains(keys(var.buckets), layer)
    ]
  }
  with_statements = { for r, s in local.statements : r => s if length(s) > 0 }
}

resource "aws_iam_role" "role" {
  for_each = local.roles
  name     = "clinic-${var.environment}-${each.key}"
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = var.trusted_principal_arns }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "access" {
  for_each = local.with_statements
  name     = "layer-access"
  role     = aws_iam_role.role[each.key].id
  policy   = jsonencode({ Version = "2012-10-17", Statement = each.value })
}

output "role_arns" {
  description = "Role ARNs by role name."
  value       = { for k, r in aws_iam_role.role : k => r.arn }
}
