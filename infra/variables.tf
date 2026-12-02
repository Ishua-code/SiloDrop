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

variable "presign_handler" {
  type        = string
  description = "Python file name (without .py) + function name for the presign Lambda. Check the file name inside src/presign"
  default     = "lambda_function.lambda_handler"
}

variable "scanner_ecr_repo" {
  type        = string
  description = "Existing ECR repository that already holds the scanner image (Terraform reuses it, it does not rebuild it)"
  default     = "silodrop-scanner"
}

variable "scanner_image_tag" {
  type        = string
  description = "Tag of the scanner image in that repository (check the tag in the ECR console)"
  default     = "latest"
}

variable "alert_email" {
  type        = string
  description = "Email address that receives alarm notifications. Put it in terraform.tfvars (git ignores that file)"

  validation {
    condition     = can(regex("@", var.alert_email))
    error_message = "Enter a valid email address."
  }
}
