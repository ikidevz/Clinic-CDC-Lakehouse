variable "environment" {
  type        = string
  description = "Environment suffix used in every table name."
}

# Run ledger and watermarks (the application reads and writes these; names mirror src/clinic/ledger.py).
resource "aws_dynamodb_table" "pipeline_runs" {
  name         = "pipeline_runs_${var.environment}"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "run_id"

  attribute {
    name = "run_id"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }
}

resource "aws_dynamodb_table" "watermarks" {
  name         = "watermarks_${var.environment}"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "source_table"

  attribute {
    name = "source_table"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }
}

output "table_names" {
  description = "Control tables."
  value       = [aws_dynamodb_table.pipeline_runs.name, aws_dynamodb_table.watermarks.name]
}
