# ---------------------------------------------------------------------------
# Email notifications. AWS emails you a confirmation link after apply:
# nothing is delivered until you click it.
# ---------------------------------------------------------------------------
resource "aws_sns_topic_subscription" "alerts_email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# ---------------------------------------------------------------------------
# Alarm 1: anything in the dead-letter queue means a message failed 3 times
# ---------------------------------------------------------------------------
resource "aws_cloudwatch_metric_alarm" "dlq_not_empty" {
  alarm_name          = "${var.name_prefix}-dlq-not-empty"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.uploads_dlq.name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching" # an idle queue stops reporting; quiet is not a problem
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# ---------------------------------------------------------------------------
# Alarm 2: the scanner raised an error (your early warning, before the DLQ fills)
# ---------------------------------------------------------------------------
resource "aws_cloudwatch_metric_alarm" "scanner_errors" {
  alarm_name          = "${var.name_prefix}-scanner-errors"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.scanner.function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# ---------------------------------------------------------------------------
# Alarm 3: an infected file was quarantined. CloudWatch cannot alarm on a log
# line directly, so a metric filter turns each "Quarantined" line into a count.
# NOTE: this depends on the scanner printing the word "Quarantined". If that
# print is ever reworded, this alarm goes silent without any error.
# ---------------------------------------------------------------------------
resource "aws_cloudwatch_log_metric_filter" "quarantined" {
  name           = "quarantined-files"
  log_group_name = aws_cloudwatch_log_group.scanner.name
  pattern        = "\"Quarantined\""

  metric_transformation {
    name      = "QuarantinedFiles"
    namespace = "SilodropTf" # different from the hand-built stack's "Silodrop", so tests on one stack never trigger the other stack's alarm
    value     = "1"
    unit      = "Count"
  }
}

resource "aws_cloudwatch_metric_alarm" "infected_file_found" {
  alarm_name          = "${var.name_prefix}-infected-file-found"
  namespace           = "SilodropTf"
  metric_name         = "QuarantinedFiles"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  depends_on = [aws_cloudwatch_log_metric_filter.quarantined]
}
