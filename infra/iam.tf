# ---------------------------------------------------------------------------
# Names and lookups used across files
# ---------------------------------------------------------------------------
locals {
  presign_name = "${var.name_prefix}-presign"
  scanner_name = "${var.name_prefix}-scanner"
}

# Reads your account ID from AWS, so it is never typed into a file
data "aws_caller_identity" "current" {}

# ---------------------------------------------------------------------------
# Tenant upload role
# Trust policy: only the presign role may become this role.
# Permission policy: PutObject on both tenant prefixes. Each upload session is
# narrowed to ONE prefix by a session policy that the presign Lambda passes.
# ---------------------------------------------------------------------------
resource "aws_iam_role" "tenant_upload" {
  name = "${var.name_prefix}-tenant-upload-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { AWS = aws_iam_role.presign.arn }
    }]
  })
}

resource "aws_iam_role_policy" "tenant_upload" {
  name = "tenant-upload-put"
  role = aws_iam_role.tenant_upload.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = "s3:PutObject"
      Resource = [
        "${aws_s3_bucket.uploads.arn}/tenant-a/*",
        "${aws_s3_bucket.uploads.arn}/tenant-b/*",
      ]
    }]
  })
}

# ---------------------------------------------------------------------------
# Presign role (the presign Lambda runs as this)
# It has NO S3 permission on purpose: its only power is to become the tenant
# role, narrowed to one tenant. A bug in the function therefore cannot write
# to S3 outside that session.
# ---------------------------------------------------------------------------
resource "aws_iam_role" "presign" {
  name = "${var.name_prefix}-presign-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "presign" {
  name = "presign-permissions"
  role = aws_iam_role.presign.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "WriteOwnLogs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = "${aws_cloudwatch_log_group.presign.arn}:*"
      },
      {
        Sid      = "AssumeTenantUploadRoleOnly"
        Effect   = "Allow"
        Action   = "sts:AssumeRole"
        Resource = aws_iam_role.tenant_upload.arn
      },
    ]
  })
}

# ---------------------------------------------------------------------------
# Scanner role (the scanner Lambda runs as this). Mirrors the proven
# hand-built silodrop-scanner-policy, plus quarantine and audit permissions.
# It cannot read the quarantine bucket, and it can only ADD audit entries.
# ---------------------------------------------------------------------------
resource "aws_iam_role" "scanner" {
  name = "${var.name_prefix}-scanner-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "scanner" {
  name = "scanner-permissions"
  role = aws_iam_role.scanner.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadUploadsOnly"
        Effect = "Allow"
        Action = "s3:GetObject"
        Resource = [
          "${aws_s3_bucket.uploads.arn}/tenant-a/*",
          "${aws_s3_bucket.uploads.arn}/tenant-b/*",
        ]
      },
      {
        Sid    = "ReadFromScanQueue"
        Effect = "Allow"
        Action = [
          "sqs:ReceiveMessage",
          "sqs:DeleteMessage",
          "sqs:GetQueueAttributes",
        ]
        Resource = aws_sqs_queue.uploads.arn
      },
      {
        Sid      = "UpdateScanStatus"
        Effect   = "Allow"
        Action   = "dynamodb:UpdateItem"
        Resource = aws_dynamodb_table.documents.arn
      },
      {
        Sid    = "WriteOwnLogs"
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = "${aws_cloudwatch_log_group.scanner.arn}:*"
      },
      {
        Sid      = "WriteToQuarantine"
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.quarantine.arn}/*"
      },
      {
        Sid    = "DeleteScannedSourceUploads"
        Effect = "Allow"
        Action = "s3:DeleteObject"
        Resource = [
          "${aws_s3_bucket.uploads.arn}/tenant-a/*",
          "${aws_s3_bucket.uploads.arn}/tenant-b/*",
        ]
      },
      {
        Sid      = "WriteAuditRecord"
        Effect   = "Allow"
        Action   = "dynamodb:PutItem"
        Resource = aws_dynamodb_table.audit.arn
      },
    ]
  })
}
