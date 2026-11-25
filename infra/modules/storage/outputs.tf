output "bucket_names" {
  description = "Bucket names by role."
  value       = local.names
}

output "bucket_arns" {
  description = "Bucket ARNs by role."
  value       = { for r, b in aws_s3_bucket.this : r => b.arn }
}

output "kms_key_arn" {
  description = "ARN of the customer managed key."
  value       = aws_kms_key.this.arn
}
