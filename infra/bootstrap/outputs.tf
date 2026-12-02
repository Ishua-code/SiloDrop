output "github_deploy_role_arn" {
  description = "Put this in GitHub: Settings > Secrets and variables > Actions > Variables > AWS_DEPLOY_ROLE_ARN"
  value       = aws_iam_role.github_deploy.arn
}
