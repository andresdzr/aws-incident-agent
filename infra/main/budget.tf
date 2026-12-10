# Adopta el Budget creado a mano en la fase 0 (no lo recrea).
/*
import {
  to = aws_budgets_budget.monthly
  id = "364424789352:incident-agent-mensual"
}
*/

locals {
  budget_alerts = [
    { type = "ACTUAL", threshold = 50 },
    { type = "ACTUAL", threshold = 80 },
    { type = "ACTUAL", threshold = 100 },
    { type = "FORECASTED", threshold = 100 },
  ]
}

resource "aws_budgets_budget" "monthly" {
  name         = "incident-agent-mensual"
  budget_type  = "COST"
  limit_amount = "3.0"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = local.budget_alerts

    content {
      notification_type          = notification.value.type
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value.threshold
      threshold_type             = "PERCENTAGE"
      subscriber_email_addresses = [var.budget_email]
    }
  }

  lifecycle {
    ignore_changes = [metrics]
  }
}