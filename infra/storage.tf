# ---------------------------------------------------------------------------
# Upload bucket: where tenants' files land (private, encrypted)
# ---------------------------------------------------------------------------
resource "aws_s3_bucket" "uploads" {
  bucket = "${var.name_prefix}-uploads-${var.bucket_suffix}"

  # LEARNING STACK ONLY: lets `terraform destroy` delete the bucket even when it
  # holds test files. Do not copy this setting into anything holding real data.
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "uploads" {
  bucket                  = aws_s3_bucket.uploads.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "uploads" {
  bucket = aws_s3_bucket.uploads.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256" # SSE-S3, so no KMS permissions are needed
    }
  }
}

# ---------------------------------------------------------------------------
# Quarantine bucket: infected files go here. A separate bucket means separate
# permissions, so a mistake on the upload bucket cannot expose infected files.
# It must never get an event notification, or copying a file in would trigger a scan.
# ---------------------------------------------------------------------------
resource "aws_s3_bucket" "quarantine" {
  bucket = "${var.name_prefix}-quarantine-${var.bucket_suffix}"

  # LEARNING STACK ONLY, same reason as above.
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "quarantine" {
  bucket                  = aws_s3_bucket.quarantine.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "quarantine" {
  bucket = aws_s3_bucket.quarantine.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "quarantine" {
  bucket = aws_s3_bucket.quarantine.id

  rule {
    id     = "expire-quarantine"
    status = "Enabled"

    filter {} # applies to every object

    expiration {
      days = var.quarantine_retention_days
    }
  }
}

# ---------------------------------------------------------------------------
# DynamoDB: latest status per file, and an append-only history
# ---------------------------------------------------------------------------
resource "aws_dynamodb_table" "documents" {
  name         = "${var.name_prefix}-documents"
  billing_mode = "PAY_PER_REQUEST" # on-demand: no capacity to size, no idle cost
  hash_key     = "tenant_id"
  range_key    = "object_key"

  attribute {
    name = "tenant_id"
    type = "S"
  }

  attribute {
    name = "object_key"
    type = "S"
  }
}

resource "aws_dynamodb_table" "audit" {
  name         = "${var.name_prefix}-audit-log"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "tenant_id"
  range_key    = "event_id" # timestamp + unique id, so a tenant's events sort by time

  attribute {
    name = "tenant_id"
    type = "S"
  }

  attribute {
    name = "event_id"
    type = "S"
  }
}

# ---------------------------------------------------------------------------
# SQS: the work queue and its dead-letter queue
# ---------------------------------------------------------------------------
resource "aws_sqs_queue" "uploads_dlq" {
  name                      = "${var.name_prefix}-uploads-dlq"
  message_retention_seconds = 1209600 # 14 days (the maximum). Retention keeps counting from the
  # message's first arrival, so the DLQ needs the longest setting to give you time to look.
  sqs_managed_sse_enabled = true
}

resource "aws_sqs_queue" "uploads" {
  name = "${var.name_prefix}-uploads"

  # 6x the scanner timeout: Lambda's own rule of thumb, so a slow scan is not handed out twice
  visibility_timeout_seconds = var.scanner_timeout_seconds * 6
  sqs_managed_sse_enabled    = true

  # After max_receive_count failed receives, SQS moves the message to the DLQ
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.uploads_dlq.arn
    maxReceiveCount     = var.max_receive_count
  })
}

# ---------------------------------------------------------------------------
# SNS: where alarms send their notifications (email subscription comes on Day 17)
# ---------------------------------------------------------------------------
resource "aws_sns_topic" "alerts" {
  name = "${var.name_prefix}-alerts"
}
