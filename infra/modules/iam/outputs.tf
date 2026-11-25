output "role_arns" {
  description = "Role ARNs by key: the five function keys, glue and state_machine."
  value       = { for k, r in aws_iam_role.this : k => r.arn }
}

output "function_arns" {
  description = "Lambda function ARNs by key, built from the names."
  value       = local.function_arns
}

output "state_machine_arn" {
  description = "State machine ARN, built from the name."
  value       = local.state_machine_arn
}
