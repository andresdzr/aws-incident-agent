locals {
  diagnoser_name = "${var.project}-diagnoser"
}

# --- Empaquetado ---------------------------------------------------------
data "archive_file" "diagnoser" {
  type             = "zip"
  source_dir       = "${path.module}/../../app/diagnoser"
  output_path      = "${path.module}/build/diagnoser.zip"
  excludes         = ["__pycache__"]
  output_file_mode = "0666"
}

# --- Logs ----------------------------------------------------------------
resource "aws_cloudwatch_log_group" "diagnoser" {
  name              = "/aws/lambda/${local.diagnoser_name}"
  retention_in_days = 7
}

# --- Rol de ejecución ----------------------------------------------------
resource "aws_iam_role" "diagnoser" {
  name               = local.diagnoser_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "diagnoser" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.diagnoser.arn}:*"]
  }
}

resource "aws_iam_role_policy" "diagnoser" {
  name   = "diagnoser"
  role   = aws_iam_role.diagnoser.id
  policy = data.aws_iam_policy_document.diagnoser.json
}

# --- Función -------------------------------------------------------------
resource "aws_lambda_function" "diagnoser" {
  function_name    = local.diagnoser_name
  role             = aws_iam_role.diagnoser.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "handler.handler"
  memory_size      = 128
  timeout          = 10
  filename         = data.archive_file.diagnoser.output_path
  source_code_hash = data.archive_file.diagnoser.output_base64sha256

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.diagnoser.name
  }

  depends_on = [aws_iam_role_policy.diagnoser]
}