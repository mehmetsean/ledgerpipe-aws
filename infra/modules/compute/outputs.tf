output "function_arns" {
  description = "Lambda function ARNs by key."
  value       = { for k, f in aws_lambda_function.this : k => f.arn }
}

output "glue_job_name" {
  description = "Name of the Glue job."
  value       = aws_glue_job.transform.name
}

output "code_hash" {
  description = "Base64 SHA-256 of the code zip."
  value       = data.archive_file.code.output_base64sha256
}
