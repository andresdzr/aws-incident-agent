output "state_bucket" {
  value = aws_s3_bucket.tfstate.bucket
}

output "plan_role_arn" {
  value = aws_iam_role.gha_plan.arn
}

output "deploy_role_arn" {
  value = aws_iam_role.gha_deploy.arn
}