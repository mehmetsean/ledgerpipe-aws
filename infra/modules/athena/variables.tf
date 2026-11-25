variable "results_bucket" {
  description = "Name of the bucket that holds query results."
  type        = string
}

variable "kms_key_arn" {
  description = "Key that encrypts query results."
  type        = string
}

variable "bytes_scanned_cutoff_per_query" {
  description = "Scan limit per query in bytes."
  type        = number
  default     = 1073741824

  validation {
    condition     = var.bytes_scanned_cutoff_per_query >= 10000000
    error_message = "Athena needs a cutoff of at least 10000000 bytes."
  }
}
