variable "environment" {
  type        = string
  default     = "dev"
  description = "Deployment environment: dev, test or prod. Part of every resource name (layer + environment)."

  validation {
    condition     = contains(["dev", "test", "prod"], var.environment)
    error_message = "environment must be dev, test or prod."
  }
}

variable "aws_region" {
  type        = string
  default     = "us-east-1"
  description = "AWS region."
}

variable "emulator_endpoint" {
  type        = string
  default     = "http://localhost:4566"
  description = "Floci endpoint. Set to an empty string to deploy to real AWS with the default credential chain."
}

variable "trusted_principal_arns" {
  type        = list(string)
  default     = ["arn:aws:iam::000000000000:root"]
  description = "Principals allowed to assume the pipeline roles. Replace with your account root or SSO role ARNs on real AWS."

  validation {
    condition     = alltrue([for a in var.trusted_principal_arns : a != "*"])
    error_message = "A wildcard trust principal is not allowed."
  }
}

variable "bronze_retention_days" {
  type        = number
  default     = 30
  description = "Retention of processed bronze files. Never shorter than the pipeline's lookback_days (14); the application enforces it too."

  validation {
    condition     = var.bronze_retention_days >= 14
    error_message = "bronze_retention_days must be at least the 14-day restatement window."
  }
}

variable "archive_expiry_days" {
  type        = number
  default     = 365
  description = "Days after which archived bronze objects (_archive/) expire."
}

variable "sandbox_ttl_days" {
  type        = number
  default     = 30
  description = "Days after which sandbox objects expire."
}
