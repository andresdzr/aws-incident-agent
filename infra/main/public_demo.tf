# Demo pública: la web llama a este API para romper la demo-app y ver el diagnóstico.
locals {
  public_demo_name = "${var.project}-public-demo"
  public_demo_arn  = "arn:aws:lambda:${var.region}:${local.account_id}:function:${local.public_demo_name}"
}

# --- Empaquetado ---------------------------------------------------------
data "archive_file" "public_demo" {
  type             = "zip"
  source_dir       = "${path.module}/../../app/demo_api"
  output_path      = "${path.module}/build/public_demo.zip"
  excludes         = ["__pycache__"]
  output_file_mode = "0666"
}

# --- Logs ----------------------------------------------------------------
resource "aws_cloudwatch_log_group" "public_demo" {
  name              = "/aws/lambda/${local.public_demo_name}"
  retention_in_days = 7
}

# --- Rol que usa EventBridge Scheduler para lanzar el arreglo --------------
data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "public_demo_scheduler" {
  name               = "${local.public_demo_name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}

data "aws_iam_policy_document" "public_demo_scheduler" {
  statement {
    sid       = "InvokeFix"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.public_demo_arn]
  }
}

resource "aws_iam_role_policy" "public_demo_scheduler" {
  name   = "invoke-public-demo"
  role   = aws_iam_role.public_demo_scheduler.id
  policy = data.aws_iam_policy_document.public_demo_scheduler.json
}

# --- Rol de ejecución de la Lambda ---------------------------------------
resource "aws_iam_role" "public_demo" {
  name               = local.public_demo_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "public_demo" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.public_demo.arn}:*"]
  }

  statement {
    sid = "DemoStateInDiagnosesTable"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:Scan",
    ]
    resources = [aws_dynamodb_table.diagnoses.arn]
  }

  statement {
    sid       = "BreakAndFixCode"
    actions   = ["ssm:PutParameter"]
    resources = [aws_ssm_parameter.fault_mode.arn]
  }

  statement {
    sid       = "BreakAndFixConcurrency"
    actions   = ["lambda:PutFunctionConcurrency", "lambda:DeleteFunctionConcurrency"]
    resources = [aws_lambda_function.demo_app.arn]
  }

  statement {
    sid       = "InvokeSelfForTraffic"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.public_demo_arn]
  }

  statement {
    sid       = "ScheduleFix"
    actions   = ["scheduler:CreateSchedule"]
    resources = ["arn:aws:scheduler:${var.region}:${local.account_id}:schedule/default/${var.project}-demo-fix-*"]
  }

  statement {
    sid       = "PassSchedulerRole"
    actions   = ["iam:PassRole"]
    resources = [aws_iam_role.public_demo_scheduler.arn]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["scheduler.amazonaws.com"]
    }
  }

  statement {
    sid       = "ReadAlarmState"
    actions   = ["cloudwatch:DescribeAlarms"]
    resources = ["*"] # DescribeAlarms no admite permisos por recurso
  }
}

resource "aws_iam_role_policy" "public_demo" {
  name   = "public-demo"
  role   = aws_iam_role.public_demo.id
  policy = data.aws_iam_policy_document.public_demo.json
}

# --- Función -------------------------------------------------------------
resource "aws_lambda_function" "public_demo" {
  function_name    = local.public_demo_name
  role             = aws_iam_role.public_demo.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "handler.lambda_handler"
  memory_size      = 128
  timeout          = 200 # la acción traffic tarda ~1-2 min; las rutas del API, < 1 s
  filename         = data.archive_file.public_demo.output_path
  source_code_hash = data.archive_file.public_demo.output_base64sha256

  environment {
    variables = {
      TABLE_NAME         = aws_dynamodb_table.diagnoses.name
      DAILY_QUOTA        = var.public_demo_daily_quota
      FAULT_PARAM        = aws_ssm_parameter.fault_mode.name
      DEMO_APP_FUNCTION  = aws_lambda_function.demo_app.function_name
      DEMO_APP_URL       = "${aws_apigatewayv2_api.demo_app.api_endpoint}/items"
      SCHEDULER_ROLE_ARN = aws_iam_role.public_demo_scheduler.arn
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.public_demo.name
  }

  depends_on = [aws_iam_role_policy.public_demo]
}

# traffic y fix llegan de forma asíncrona: un reintento como mucho
resource "aws_lambda_function_event_invoke_config" "public_demo" {
  function_name                = aws_lambda_function.public_demo.function_name
  maximum_retry_attempts       = 1
  maximum_event_age_in_seconds = 600
}

# --- HTTP API público ----------------------------------------------------
resource "aws_apigatewayv2_api" "public_demo" {
  name          = local.public_demo_name
  protocol_type = "HTTP"

  cors_configuration {
    allow_origins = var.public_demo_allowed_origins
    allow_methods = ["GET", "POST"]
    allow_headers = ["content-type"]
    max_age       = 3600
  }
}

resource "aws_apigatewayv2_integration" "public_demo" {
  api_id                 = aws_apigatewayv2_api.public_demo.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.public_demo.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "public_demo" {
  for_each = toset(["POST /demo/break", "GET /demo/status/{id}"])

  api_id    = aws_apigatewayv2_api.public_demo.id
  route_key = each.value
  target    = "integrations/${aws_apigatewayv2_integration.public_demo.id}"
}

resource "aws_cloudwatch_log_group" "public_demo_access" {
  name              = "/aws/apigateway/${local.public_demo_name}"
  retention_in_days = 7
}

resource "aws_apigatewayv2_stage" "public_demo" {
  api_id      = aws_apigatewayv2_api.public_demo.id
  name        = "$default"
  auto_deploy = true

  # Romper: 1 petición/s con ráfagas de 2 para todo el mundo
  route_settings {
    route_key              = "POST /demo/break"
    throttling_rate_limit  = 1
    throttling_burst_limit = 2
  }

  # Estado: la web pregunta cada 3 s, así que hay margen para varios visitantes
  route_settings {
    route_key              = "GET /demo/status/{id}"
    throttling_rate_limit  = 5
    throttling_burst_limit = 10
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.public_demo_access.arn
    format = jsonencode({
      requestId = "$context.requestId"
      ip        = "$context.identity.sourceIp"
      routeKey  = "$context.routeKey"
      status    = "$context.status"
      latency   = "$context.responseLatency"
    })
  }

  depends_on = [aws_apigatewayv2_route.public_demo]
}

resource "aws_lambda_permission" "public_demo_api" {
  statement_id  = "AllowPublicDemoApiInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.public_demo.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.public_demo.execution_arn}/*/*/demo/*"
}