variable "landing_bucket" {
  description = "Name of the landing bucket that sends the events."
  type        = string
}

variable "function_arns" {
  description = "Lambda function ARNs by key: on_landing, quality_gate, run_report, copy_to_bronze, swap_silver."
  type        = map(string)
}

variable "role_arn" {
  description = "Role the state machine runs as."
  type        = string
}

variable "state_machine_name" {
  description = "Name of the state machine."
  type        = string
}

variable "glue_job_name" {
  description = "Name of the Glue job that the Transform state starts."
  type        = string
}

variable "workgroup_name" {
  description = "Name of the Athena workgroup that runs the view queries."
  type        = string
}
