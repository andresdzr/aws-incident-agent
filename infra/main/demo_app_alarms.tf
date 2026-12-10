locals {
  demo_app_function_dimensions = {
    FunctionName = aws_lambda_function.demo_app.function_name
  }
}

resource "aws_cloudwatch_metric_alarm" "demo_app_errors" {
  alarm_name          = "${aws_lambda_function.demo_app.function_name}-errors"
  alarm_description   = "La Lambda demo-app ha fallado al menos una vez en 1 minuto (incluye timeouts)."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = local.demo_app_function_dimensions
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "demo_app_duration" {
  alarm_name          = "${aws_lambda_function.demo_app.function_name}-duration"
  alarm_description   = "La duración máxima de demo-app supera el 90 % de su timeout: riesgo de timeout."
  namespace           = "AWS/Lambda"
  metric_name         = "Duration"
  dimensions          = local.demo_app_function_dimensions
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = aws_lambda_function.demo_app.timeout * 1000 * 0.9
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "demo_app_throttles" {
  alarm_name          = "${aws_lambda_function.demo_app.function_name}-throttles"
  alarm_description   = "Lambda ha rechazado invocaciones de demo-app por límite de concurrencia."
  namespace           = "AWS/Lambda"
  metric_name         = "Throttles"
  dimensions          = local.demo_app_function_dimensions
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
}