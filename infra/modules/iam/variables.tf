variable "landing_bucket" {
  description = "Name of the landing bucket."
  type        = string
}

variable "lake_bucket" {
  description = "Name of the lake bucket."
  type        = string
}

variable "results_bucket" {
  description = "Name of the Athena results bucket."
  type        = string
}

variable "kms_key_arn" {
  description = "ARN of the key that encrypts the buckets."
  type        = string
}

variable "function_names" {
  description = "Lambda function names by key: on_landing, quality_gate, run_report, copy_to_bronze, swap_silver."
  type        = map(string)

  validation {
    condition     = toset(keys(var.function_names)) == toset(["on_landing", "quality_gate", "run_report", "copy_to_bronze", "swap_silver"])
    error_message = "function_names needs exactly the keys on_landing, quality_gate, run_report, copy_to_bronze and swap_silver."
  }
}

variable "glue_job_name" {
  description = "Name of the Glue job."
  type        = string
}

variable "state_machine_name" {
  description = "Name of the state machine."
  type        = string
}

variable "workgroup_name" {
  description = "Name of the Athena workgroup."
  type        = string
}

variable "silver_tables" {
  description = "Names of the tables in the silver database."
  type        = list(string)
}

variable "partitioned_table" {
  description = "Silver table that has partitions."
  type        = string
  default     = "journal_lines"
}
