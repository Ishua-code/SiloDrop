output "uploads_bucket" {
  value = aws_s3_bucket.uploads.bucket
}

output "quarantine_bucket" {
  value = aws_s3_bucket.quarantine.bucket
}

output "documents_table" {
  value = aws_dynamodb_table.documents.name
}

output "audit_table" {
  value = aws_dynamodb_table.audit.name
}

output "uploads_queue_url" {
  value = aws_sqs_queue.uploads.url
}

output "dlq_url" {
  value = aws_sqs_queue.uploads_dlq.url
}

output "alerts_topic_arn" {
  value = aws_sns_topic.alerts.arn
}

output "presign_function_name" {
  value = aws_lambda_function.presign.function_name
}

output "scanner_function_name" {
  value = aws_lambda_function.scanner.function_name
}
