# ---------------------------------------------------------------------------
# Log groups: created by Terraform so retention is set (1 week) from the start
# ---------------------------------------------------------------------------
resource "aws_cloudwatch_log_group" "presign" {
  name              = "/aws/lambda/${local.presign_name}"
  retention_in_days = 7
}

resource "aws_cloudwatch_log_group" "scanner" {
  name              = "/aws/lambda/${local.scanner_name}"
  retention_in_days = 7
}

# ---------------------------------------------------------------------------
# Presign Lambda: a zip of the src/presign folder
# ---------------------------------------------------------------------------
data "archive_file" "presign" {
  type        = "zip"
  source_dir  = "${path.module}/../src/presign"
  output_path = "${path.module}/build/presign.zip"
}

resource "aws_lambda_function" "presign" {
  function_name = local.presign_name
  role          = aws_iam_role.presign.arn
  runtime       = "python3.12"
  handler       = var.presign_handler
  timeout       = 10 # the function makes an extra STS call, so the 3 s default is too short
  memory_size   = 128

  filename         = data.archive_file.presign.output_path
  source_code_hash = data.archive_file.presign.output_base64sha256 # redeploys when the code changes

  environment {
    variables = {
      BUCKET_NAME     = aws_s3_bucket.uploads.bucket
      UPLOAD_ROLE_ARN = aws_iam_role.tenant_upload.arn
    }
  }

  depends_on = [
    aws_iam_role_policy.presign,
    aws_cloudwatch_log_group.presign,
  ]
}

# ---------------------------------------------------------------------------
# Scanner Lambda: reuses the container image already in ECR (no rebuild, no push).
# The image is pinned by digest, so the exact image that was tested is the one deployed.
# ---------------------------------------------------------------------------
data "aws_ecr_repository" "scanner" {
  name = var.scanner_ecr_repo
}

data "aws_ecr_image" "scanner" {
  repository_name = data.aws_ecr_repository.scanner.name
  image_tag       = var.scanner_image_tag
}

resource "aws_lambda_function" "scanner" {
  function_name = local.scanner_name
  role          = aws_iam_role.scanner.arn
  package_type  = "Image"
  image_uri     = "${data.aws_ecr_repository.scanner.repository_url}@${data.aws_ecr_image.scanner.image_digest}"
  timeout       = var.scanner_timeout_seconds
  memory_size   = 2048 # measured peak was 1164 MB; the default 128 MB got the function killed

  environment {
    variables = {
      TABLE_NAME        = aws_dynamodb_table.documents.name
      AUDIT_TABLE       = aws_dynamodb_table.audit.name
      QUARANTINE_BUCKET = aws_s3_bucket.quarantine.bucket
    }
  }

  depends_on = [
    aws_iam_role_policy.scanner,
    aws_cloudwatch_log_group.scanner,
  ]
}

# ---------------------------------------------------------------------------
# SQS trigger: the queue invokes the scanner, one message at a time
# ---------------------------------------------------------------------------
resource "aws_lambda_event_source_mapping" "scanner" {
  event_source_arn = aws_sqs_queue.uploads.arn
  function_name    = aws_lambda_function.scanner.arn
  batch_size       = 1
  enabled          = true

  # The role must be allowed to read the queue BEFORE the trigger is created
  depends_on = [aws_iam_role_policy.scanner]
}
