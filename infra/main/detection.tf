# --- Regla: qué eventos nos interesan ------------------------------------
resource "aws_cloudwatch_event_rule" "alarm_to_diagnoser" {
  name        = "${var.project}-alarm-to-diagnoser"
  description = "Envía al diagnoser las alarmas del proyecto que pasan a ALARM."

  event_pattern = jsonencode({
    source        = ["aws.cloudwatch"]
    "detail-type" = ["CloudWatch Alarm State Change"]
    detail = {
      alarmName = [{ prefix = "${var.project}-" }]
      state     = { value = ["ALARM"] }
    }
  })
}

# --- Cola de mensajes fallidos (DLQ) -------------------------------------
resource "aws_sqs_queue" "diagnoser_dlq" {
  name                      = "${var.project}-diagnoser-dlq"
  message_retention_seconds = 1209600 # 14 días, el máximo de SQS
  sqs_managed_sse_enabled   = true
}

data "aws_iam_policy_document" "diagnoser_dlq" {
  statement {
    sid       = "AllowAlarmRuleToSend"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.diagnoser_dlq.arn]

    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_cloudwatch_event_rule.alarm_to_diagnoser.arn]
    }
  }
}

resource "aws_sqs_queue_policy" "diagnoser_dlq" {
  queue_url = aws_sqs_queue.diagnoser_dlq.id
  policy    = data.aws_iam_policy_document.diagnoser_dlq.json
}

# --- Destino: a quién se entregan ----------------------------------------
resource "aws_cloudwatch_event_target" "diagnoser" {
  rule      = aws_cloudwatch_event_rule.alarm_to_diagnoser.name
  target_id = "diagnoser"
  arn       = aws_lambda_function.diagnoser.arn

  retry_policy {
    maximum_retry_attempts       = 3
    maximum_event_age_in_seconds = 3600
  }

  dead_letter_config {
    arn = aws_sqs_queue.diagnoser_dlq.arn
  }
}

# --- Permiso: EventBridge puede invocar la Lambda ------------------------
resource "aws_lambda_permission" "diagnoser_from_eventbridge" {
  statement_id  = "AllowEventBridgeInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.diagnoser.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.alarm_to_diagnoser.arn
}