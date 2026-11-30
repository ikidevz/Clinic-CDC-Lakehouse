output "bucket_names" {
  description = "Lake buckets by layer."
  value       = module.storage.bucket_names
}

output "glue_databases" {
  description = "Glue databases registered for bronze, silver and gold."
  value       = module.catalog.databases
}

output "ecr_repository_url" {
  description = "Repository the pipeline image is pushed to (scripts/00_build_image.py)."
  value       = aws_ecr_repository.pipeline.repository_url
}

output "role_arns" {
  description = "IAM roles generated from config/access_model.json."
  value       = module.iam.role_arns
}
