output "demo_api_url" {
  description = "URL base del HTTP API de la demo app"
  value       = aws_apigatewayv2_api.demo_app.api_endpoint
}

output "demo_app_function_name" {
  value = aws_lambda_function.demo_app.function_name
}

output "items_table_name" {
  value = aws_dynamodb_table.items.name
}

output "fault_mode_parameter" {
  value = aws_ssm_parameter.fault_mode.name
}

output "public_demo_api_url" {
  description = "URL base del API de la demo pública (VITE_DEMO_API_URL en la web)"
  value       = aws_apigatewayv2_api.public_demo.api_endpoint
}