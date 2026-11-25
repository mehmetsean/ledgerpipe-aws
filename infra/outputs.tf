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

output "function_names" {
  description = "Lambda function names by key."
  value       = local.function_names
}

output "glue_job_name" {
  description = "Glue job name."
  value       = module.compute.glue_job_name
}

output "state_machine_arn" {
  description = "ARN of the state machine."
  value       = module.orchestration.state_machine_arn
}

output "rule_name" {
  description = "Name of the EventBridge rule on the manifest object."
  value       = module.orchestration.rule_name
}
