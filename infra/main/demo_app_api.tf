resource "aws_apigatewayv2_api" "demo_app" {
  name          = "${var.project}-demo-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "demo_app" {
  api_id                 = aws_apigatewayv2_api.demo_app.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.demo_app.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "items" {
  for_each = toset(["GET /items", "POST /items"])

  api_id    = aws_apigatewayv2_api.demo_app.id
  route_key = each.value
  target    = "integrations/${aws_apigatewayv2_integration.demo_app.id}"
}

resource "aws_cloudwatch_log_group" "demo_api_access" {
  name              = "/aws/apigateway/${var.project}-demo-api"
  retention_in_days = 7
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.demo_app.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_rate_limit  = 5
    throttling_burst_limit = 10
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.demo_api_access.arn
    format = jsonencode({
      requestId         = "$context.requestId"
      routeKey          = "$context.routeKey"
      status            = "$context.status"
      responseLatency   = "$context.responseLatency"
      integrationStatus = "$context.integrationStatus"
      integrationError  = "$context.integrationErrorMessage"
      lambdaRequestId   = "$context.integration.requestId"
    })
  }
}

resource "aws_lambda_permission" "api_invoke" {
  statement_id  = "AllowHttpApiInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.demo_app.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.demo_app.execution_arn}/*/*/items"
}