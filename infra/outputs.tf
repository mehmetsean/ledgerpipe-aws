output "bucket_names" {
  description = "Bucket names by role."
  value       = module.storage.bucket_names
}

output "kms_key_arn" {
  description = "ARN of the key that encrypts the buckets and query results."
  value       = module.storage.kms_key_arn
}

output "database_names" {
  description = "Glue database names by layer."
  value       = module.catalog.database_names
}

output "workgroup_name" {
  description = "Athena workgroup name."
  value       = module.athena.workgroup_name
}
