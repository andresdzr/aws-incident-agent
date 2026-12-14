locals {
  demo_app_name = "${var.project}-demo-app"
}

resource "aws_dynamodb_table" "items" {
  name         = "${var.project}-items"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id"

  attribute {
    name = "id"
    type = "S"
  }
}

resource "aws_ssm_parameter" "fault_mode" {
  name        = "/${var.project}/fault_mode"
  description = "Interruptor de fallos de la demo app: modo[+banderas], ver app/demo_app/handler.py"
  type        = "String"
  value       = "none"

  lifecycle {
    ignore_changes = [value]
  }
}