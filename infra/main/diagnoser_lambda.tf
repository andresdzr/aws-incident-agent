data "aws_caller_identity" "current" {}

locals {
  diagnoser_name = "${var.project}-diagnoser"
  account_id     = data.aws_caller_identity.current.account_id
  # Modelo de producción + modelos que solo se usan en la evaluación (fase 8)
  agent_model_ids = distinct(concat([var.bedrock_model_id], var.eval_model_ids))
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

  statement {
    sid     = "ReadProjectLambdaLogs"
    actions = ["logs:FilterLogEvents"]
    resources = [
      "arn:aws:logs:${var.region}:${local.account_id}:log-group:/aws/lambda/${var.project}-*",
      "arn:aws:logs:${var.region}:${local.account_id}:log-group:/aws/lambda/${var.project}-*:*",
    ]
  }

  statement {
    sid       = "ReadProjectLambdaConfig"
    actions   = ["lambda:GetFunctionConfiguration", "lambda:GetFunctionConcurrency"]
    resources = ["arn:aws:lambda:${var.region}:${local.account_id}:function:${var.project}-*"]
  }

  statement {
    sid = "ReadProjectRolePolicies"
    actions = [
      "iam:GetRole",
      "iam:ListRolePolicies",
      "iam:GetRolePolicy",
      "iam:ListAttachedRolePolicies",
      "iam:SimulatePrincipalPolicy",
    ]
    resources = ["arn:aws:iam::${local.account_id}:role/${var.project}-*"]
  }

  statement {
    sid       = "CheckProjectTables"
    actions   = ["dynamodb:DescribeTable"]
    resources = ["arn:aws:dynamodb:${var.region}:${local.account_id}:table/${var.project}-*"]
  }

  statement {
    sid       = "ListTables"
    actions   = ["dynamodb:ListTables"]
    resources = ["*"] # ListTables no admite permisos por recurso
  }

  statement {
    sid       = "ReadMetrics"
    actions   = ["cloudwatch:GetMetricData"]
    resources = ["*"] # GetMetricData no admite permisos por recurso
  }

  statement {
    sid     = "InvokeModel"
    actions = ["bedrock:InvokeModel"]
    resources = flatten([
      for id in local.agent_model_ids : [
        "arn:aws:bedrock:${var.region}:${local.account_id}:inference-profile/${id}",
        "arn:aws:bedrock:*::foundation-model/${trimprefix(id, "eu.")}",
      ]
    ])
  }

  statement {
    sid       = "SearchRunbooks"
    actions   = ["s3vectors:QueryVectors", "s3vectors:GetVectors"]
    resources = [aws_s3vectors_index.runbooks.index_arn]
  }

  statement {
    sid       = "EmbedQueries"
    actions   = ["bedrock:InvokeModel"]
    resources = ["arn:aws:bedrock:${var.region}::foundation-model/amazon.titan-embed-text-v2:0"]
  }

  statement {
    sid       = "ReadTelegramSecrets"
    actions   = ["ssm:GetParameters"]
    resources = ["arn:aws:ssm:${var.region}:${local.account_id}:parameter/${var.project}/telegram/*"]
  }

  statement {
    sid       = "DiagnosesTable"
    actions   = ["dynamodb:PutItem", "dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.diagnoses.arn]
  }

  statement {
    sid       = "FailedEventsToDlq"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.diagnoser_dlq.arn]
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
  memory_size      = 256
  timeout          = 90 # margen para modelos más lentos en la evaluación
  filename         = data.archive_file.diagnoser.output_path
  source_code_hash = data.archive_file.diagnoser.output_base64sha256

  environment {
    variables = {
      TABLE_NAME      = aws_dynamodb_table.diagnoses.name
      MODEL_ID        = var.bedrock_model_id
      AGENT_VERSION   = var.agent_version
      RUNBOOKS_BUCKET = aws_s3vectors_vector_bucket.runbooks.vector_bucket_name
      RUNBOOKS_INDEX  = aws_s3vectors_index.runbooks.index_name
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.diagnoser.name
  }

  depends_on = [aws_iam_role_policy.diagnoser]
}

# --- Invocación asíncrona: reintentos propios y destino de fallos ----------
resource "aws_lambda_function_event_invoke_config" "diagnoser" {
  function_name                = aws_lambda_function.diagnoser.function_name
  maximum_retry_attempts       = 1
  maximum_event_age_in_seconds = 900

  destination_config {
    on_failure {
      destination = aws_sqs_queue.diagnoser_dlq.arn
    }
  }

  depends_on = [aws_iam_role_policy.diagnoser]
}