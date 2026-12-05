variable "github_repo" {
  type        = string
  description = "Your GitHub repository as OWNER/NAME, typed exactly as GitHub shows it (matching is case-sensitive)"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repo))
    error_message = "Use the form OWNER/NAME, for example my-user/SiloDrop."
  }
}

variable "scanner_ecr_repo" {
  type        = string
  description = "ECR repository the pipeline may push the scanner image to"
  default     = "silodrop-scanner"
}

variable "deploy_function_name" {
  type        = string
  description = "The one Lambda function the pipeline may update (the hand-built scanner)"
  default     = "silodrop-scanner"
}
variable "github_owner_id" {
  description = "Numeric GitHub owner ID, as it appears in the OIDC sub claim (repo:OWNER@<this>/NAME@...)"
  type        = string
}

variable "github_repo_id" {
  description = "Numeric GitHub repository ID, as it appears in the OIDC sub claim (repo:OWNER@.../NAME@<this>)"
  type        = string
}