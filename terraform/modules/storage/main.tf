variable "environment" {
  type        = string
  description = "Environment suffix used in every bucket name."
}

variable "layers" {
  type        = list(string)
  description = "Layers that get a bucket (bronze, silver, gold, sandbox)."
}

variable "bronze_retention_days" {
  type        = number
  description = "Documented retention of processed bronze files (the pipeline archives them; see lifecycle below)."
}

variable "archive_expiry_days" {
  type        = number
  description = "Expiry of objects under _archive/."
}

variable "sandbox_ttl_days" {
  type        = number
  description = "Expiry of sandbox objects."
}

# One bucket per layer, named clinic-<layer>-<environment> (the naming function in src/clinic/settings.py builds the same name).
resource "aws_kms_key" "layer" {
  for_each                = toset(var.layers)
  description             = "clinic ${each.key} ${var.environment}"
  enable_key_rotation     = true
  deletion_window_in_days = 7
}

resource "aws_s3_bucket" "layer" {
  for_each = toset(var.layers)
  bucket   = "clinic-${each.key}-${var.environment}"
}

resource "aws_s3_bucket_ownership_controls" "layer" {
  for_each = aws_s3_bucket.layer
  bucket   = each.value.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "layer" {
  for_each                = aws_s3_bucket.layer
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Versioning protects the lake from accidental overwrite and deletion (bronze is the system of record for replays).
resource "aws_s3_bucket_versioning" "layer" {
  for_each = aws_s3_bucket.layer
  bucket   = each.value.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "layer" {
  for_each = aws_s3_bucket.layer
  bucket   = each.value.id

  rule {
    bucket_key_enabled = true

    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.layer[each.key].arn
    }
  }
}

# Encryption in transit: deny any request that is not TLS.
data "aws_iam_policy_document" "tls_only" {
  for_each = aws_s3_bucket.layer

  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [each.value.arn, "${each.value.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "tls_only" {
  for_each = aws_s3_bucket.layer
  bucket   = each.value.id
  policy   = data.aws_iam_policy_document.tls_only[each.key].json
}

# Bronze disposition: the pipeline moves processed files older than bronze_retention_days under _archive/;
# this rule expires archived objects. Unprocessed files are never touched by a lifecycle rule.
resource "aws_s3_bucket_lifecycle_configuration" "bronze" {
  bucket = aws_s3_bucket.layer["bronze"].id

  rule {
    id     = "expire-archive"
    status = "Enabled"

    filter {
      prefix = "_archive/"
    }

    expiration {
      days = var.archive_expiry_days
    }

    noncurrent_version_expiration {
      noncurrent_days = var.bronze_retention_days
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.layer]
}

# Sandbox: ad hoc objects expire after sandbox_ttl_days.
resource "aws_s3_bucket_lifecycle_configuration" "sandbox" {
  bucket = aws_s3_bucket.layer["sandbox"].id

  rule {
    id     = "sandbox-ttl"
    status = "Enabled"

    filter {
      prefix = ""
    }

    expiration {
      days = var.sandbox_ttl_days
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.layer]
}

output "bucket_names" {
  description = "Bucket names by layer."
  value       = { for k, b in aws_s3_bucket.layer : k => b.bucket }
}

output "bucket_arns" {
  description = "Bucket ARNs by layer."
  value       = { for k, b in aws_s3_bucket.layer : k => b.arn }
}
