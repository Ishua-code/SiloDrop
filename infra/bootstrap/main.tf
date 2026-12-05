# ---------------------------------------------------------------------------
# GitHub Actions -> AWS without any stored key (OIDC).
#
# How it works: when a workflow runs, GitHub gives it a short-lived signed token
# that says which repository and branch it came from. AWS checks that token,
# and if it matches the trust policy below, hands the workflow temporary
# credentials. There is no access key to leak, rotate or forget to delete.
#
# This lives in its own folder (its own state) so that destroying the main
# stack can never remove the pipeline's access.
# ---------------------------------------------------------------------------
data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

data "aws_ecr_repository" "scanner" {
  name = var.scanner_ecr_repo
}

locals {
  github_owner = split("/", var.github_repo)[0]
  github_name  = split("/", var.github_repo)[1]
  github_sub   = "repo:${local.github_owner}@${var.github_owner_id}/${local.github_name}@${var.github_repo_id}:ref:refs/heads/main"
}

# Tells AWS to trust tokens issued by GitHub. One per account: if apply says it
# already exists, someone created it earlier and it must be imported instead.
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]

  # GitHub's published certificate thumbprints (AWS no longer checks them for
  # GitHub, but older provider versions required the field)
  thumbprint_list = [
    "6938fd4d98bab03faadb97b34396831e3780aea1",
    "1c58a3a8518e8759bf075b76b750d4f2df264fcd",
  ]
}

resource "aws_iam_role" "github_deploy" {
  name = "silodrop-github-deploy-role"

  # Trust policy: WHO may become this role.
  # Only a workflow in YOUR repository, running on the main branch, with the
  # audience AWS expects. Pull requests have a different "sub" value, so they
  # cannot assume this role.
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub" = local.github_sub
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "github_deploy" {
  name = "deploy-scanner-image"
  role = aws_iam_role.github_deploy.id

  # Permission policy: WHAT the pipeline may do. Push images to ONE repository
  # and update ONE function. Nothing else in the account.
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "EcrLogin"
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*" # this action cannot be limited to one repository
      },
      {
        Sid    = "PushScannerImage"
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:InitiateLayerUpload",
          "ecr:UploadLayerPart",
          "ecr:CompleteLayerUpload",
          "ecr:PutImage",
          "ecr:BatchGetImage",
          "ecr:GetDownloadUrlForLayer",
        ]
        Resource = data.aws_ecr_repository.scanner.arn
      },
      {
        Sid    = "UpdateScannerFunction"
        Effect = "Allow"
        Action = [
          "lambda:UpdateFunctionCode",
          "lambda:GetFunctionConfiguration",
        ]
        Resource = "arn:aws:lambda:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:function:${var.deploy_function_name}"
      },
    ]
  })
}

