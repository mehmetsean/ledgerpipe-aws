variable "region" {
  description = "AWS region for the provider."
  type        = string
  default     = "us-east-1"
}

variable "bucket_prefix" {
  description = "Start of every bucket name. Bucket names are global, so pick a unique value."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{2,30}[a-z0-9]$", var.bucket_prefix))
    error_message = "bucket_prefix must be 4 to 32 lowercase letters, digits or hyphens, and start and end with a letter or digit."
  }
}

variable "bytes_scanned_cutoff_per_query" {
  description = "Athena per query scan limit in bytes. The minimum Athena accepts is 10000000."
  type        = number
  default     = 1073741824
}

variable "superseded_expiry_days" {
  description = "Days after creation when objects tagged superseded=true are expired."
  type        = number
  default     = 7
}

variable "tags" {
  description = "Tags added to every resource."
  type        = map(string)
  default     = {}
}

variable "log_retention_days" {
  description = "Days to keep Lambda logs."
  type        = number
  default     = 14
}

variable "glue_extra_py_files" {
  description = "More S3 URIs for the Glue job, such as a pyarrow wheel for Python 3.9."
  type        = list(string)
  default     = []
}
