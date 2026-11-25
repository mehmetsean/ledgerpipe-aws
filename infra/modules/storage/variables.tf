variable "bucket_prefix" {
  description = "Start of every bucket name."
  type        = string
}

variable "superseded_expiry_days" {
  description = "Days after creation when objects tagged superseded=true are expired."
  type        = number
  default     = 7
}

variable "noncurrent_expiry_days" {
  description = "Days after which noncurrent object versions are removed."
  type        = number
  default     = 30
}

variable "query_result_expiry_days" {
  description = "Days after which Athena query results are removed."
  type        = number
  default     = 30
}

variable "access_log_expiry_days" {
  description = "Days after which access logs are removed."
  type        = number
  default     = 90
}
