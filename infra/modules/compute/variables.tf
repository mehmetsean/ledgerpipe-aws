variable "function_names" {
  description = "Lambda function names by key: on_landing, quality_gate, run_report, copy_to_bronze, swap_silver."
  type        = map(string)
}

variable "role_arns" {
  description = "Role ARNs by key: the five function keys and glue."
  type        = map(string)
}

variable "glue_job_name" {
  description = "Name of the Glue job."
  type        = string
}

variable "landing_bucket" {
  description = "Name of the landing bucket."
  type        = string
}

variable "lake_bucket" {
  description = "Name of the lake bucket."
  type        = string
}

variable "kms_key_arn" {
  description = "Key that encrypts the uploaded code objects."
  type        = string
}

variable "state_machine_arn" {
  description = "ARN that on_landing starts executions on."
  type        = string
}

variable "log_retention_days" {
  description = "Days to keep Lambda logs."
  type        = number
  default     = 14
}

variable "extra_py_files" {
  description = "More S3 URIs for the Glue job, such as a pyarrow wheel for Python 3.9."
  type        = list(string)
  default     = []
}
