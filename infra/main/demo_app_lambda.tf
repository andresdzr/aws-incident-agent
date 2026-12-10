# --- Empaquetado ---------------------------------------------------------
data "archive_file" "demo_app" {
  type             = "zip"
  source_dir       = "${path.module}/../../app/demo_app"
  output_path      = "${path.module}/build/demo_app.zip"
  excludes         = ["__pycache__"]
  output_file_mode = "0666"
}

# --- Logs ----------------------------------------------------------------
resource "aws_cloudwatch_log_group" "demo_app" {
  name              = "/aws/lambda/${local.demo_app_name}"
  retention_in_days = 7
}

# --- Rol de ejecución ----------------------------------------------------
data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "demo_app" {
  name               = local.demo_app_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "demo_app" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.demo_app.arn}:*"]
  }

  statement {
    sid       = "ItemsTable"
    actions   = ["dynamodb:Scan", "dynamodb:PutItem"]
    resources = [aws_dynamodb_table.items.arn]
  }

  statement {
    sid       = "ReadFaultMode"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.fault_mode.arn]
  }
}

resource "aws_iam_role_policy" "demo_app" {
  name   = "demo-app"
  role   = aws_iam_role.demo_app.id
  policy = data.aws_iam_policy_document.demo_app.json
}

# --- Función -------------------------------------------------------------
resource "aws_lambda_function" "demo_app" {
  function_name    = local.demo_app_name
  role             = aws_iam_role.demo_app.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "handler.handler"
  memory_size      = 128
  timeout          = 3
  filename         = data.archive_file.demo_app.output_path
  source_code_hash = data.archive_file.demo_app.output_base64sha256

  environment {
    variables = {
      TABLE_NAME  = aws_dynamodb_table.items.name
      FAULT_PARAM = aws_ssm_parameter.fault_mode.name
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.demo_app.name
  }

  depends_on = [aws_iam_role_policy.demo_app]
}