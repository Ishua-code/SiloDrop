# ---------------------------------------------------------------------------
# S3 -> SQS wiring. Two parts, and the order matters:
#   1. the queue must allow S3 to send messages to it
#   2. only then can the bucket be told to send events to the queue
# ---------------------------------------------------------------------------
resource "aws_sqs_queue_policy" "uploads" {
  queue_url = aws_sqs_queue.uploads.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AllowUploadBucketToSendMessages"
      Effect    = "Allow"
      Principal = { Service = "s3.amazonaws.com" }
      Action    = "sqs:SendMessage"
      Resource  = aws_sqs_queue.uploads.arn
      Condition = {
        # Only THIS bucket, in THIS account, may send. Without this, any bucket could.
        ArnEquals    = { "aws:SourceArn" = aws_s3_bucket.uploads.arn }
        StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id }
      }
    }]
  })
}

resource "aws_s3_bucket_notification" "uploads" {
  bucket = aws_s3_bucket.uploads.id

  queue {
    queue_arn = aws_sqs_queue.uploads.arn
    events    = ["s3:ObjectCreated:*"] # create events ONLY: a delete event would send the scanner a message about a missing file
  }

  depends_on = [aws_sqs_queue_policy.uploads]
}
