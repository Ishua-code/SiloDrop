variable "name_prefix" {
  type        = string
  description = "Prefix for every resource, so this stack never clashes with the console-built one"
  default     = "silodrop-tf"
}

variable "bucket_suffix" {
  type        = string
  description = "Your own short text; makes bucket names globally unique (bucket names are shared by all of AWS)"

  validation {
    condition     = can(regex("^[a-z0-9-]{3,20}$", var.bucket_suffix))
    error_message = "Use 3 to 20 characters: lowercase letters, digits and hyphens only."
  }
}

variable "quarantine_retention_days" {
  type        = number
  description = "How long infected files are kept in the quarantine bucket before S3 deletes them"
  default     = 30
}

variable "scanner_timeout_seconds" {
  type        = number
  description = "Scanner Lambda timeout. The queue visibility timeout is derived from it (6x)"
  default     = 120
}

variable "max_receive_count" {
  type        = number
  description = "Failed receives before a message moves to the dead-letter queue"
  default     = 3
}
