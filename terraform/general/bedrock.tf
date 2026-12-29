################################################################################
# IRSA role for agentgateway's Amazon Bedrock models, plus a monthly budget.
#
# Only the ServiceAccount "agentgateway" in the namespace "ai" can assume it, and
# it may only run inference on the models below, through their inference profiles.
# A new model needs an entry here and one in
# kubernetes/apps/pitower/ai/agentgateway/config/models-bedrock.yaml.
#
# model_regions are the Regions that a profile routes to when it is called from
# `region`, from the model cards:
# https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards-amazon.html
# The empty Region is the ARN that a global profile needs:
# https://docs.aws.amazon.com/bedrock/latest/userguide/global-cross-region-inference.html
################################################################################

locals {
  bedrock_models = {
    ergo = {
      model         = "amazon.ergo-1.0"
      profile       = "global.amazon.ergo-1.0"
      region        = "eu-central-1"
      model_regions = ["eu-central-1", ""]
    }
    nova-2-lite = {
      model         = "amazon.nova-2-lite-v1:0"
      profile       = "eu.amazon.nova-2-lite-v1:0"
      region        = "eu-central-1"
      model_regions = ["eu-central-1", "eu-north-1", "eu-south-1", "eu-south-2", "eu-west-1", "eu-west-3"]
    }
    nova-lite = {
      model         = "amazon.nova-lite-v1:0"
      profile       = "eu.amazon.nova-lite-v1:0"
      region        = "eu-central-1"
      model_regions = ["eu-central-1", "eu-north-1", "eu-west-1", "eu-west-3"]
    }
  }

  bedrock_profile_arns = {
    for name, m in local.bedrock_models :
    name => "arn:aws:bedrock:${m.region}:${data.aws_caller_identity.current.account_id}:inference-profile/${m.profile}"
  }

  bedrock_invoke = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
}

data "aws_caller_identity" "current" {}

resource "aws_iam_role" "agentgateway_bedrock" {
  name = "${local.name}-agentgateway-bedrock"
  tags = local.tags

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Principal = { Federated = data.aws_iam_openid_connect_provider.kubernetes.arn }
        Action    = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "${replace(data.aws_iam_openid_connect_provider.kubernetes.url, "https://", "")}:sub" = "system:serviceaccount:ai:agentgateway"
            "${replace(data.aws_iam_openid_connect_provider.kubernetes.url, "https://", "")}:aud" = "sts.amazonaws.com"
          }
        }
      },
    ]
  })
}

# The models themselves are allowed only when called through their profile.
resource "aws_iam_role_policy" "agentgateway_bedrock" {
  name = "${local.name}-agentgateway-bedrock"
  role = aws_iam_role.agentgateway_bedrock.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid      = "Profiles"
          Effect   = "Allow"
          Action   = local.bedrock_invoke
          Resource = values(local.bedrock_profile_arns)
        },
      ],
      [
        for name, m in local.bedrock_models : {
          Sid       = "Model${replace(title(name), "-", "")}"
          Effect    = "Allow"
          Action    = local.bedrock_invoke
          Resource  = [for region in m.model_regions : "arn:aws:bedrock:${region}::foundation-model/${m.model}"]
          Condition = { StringEquals = { "bedrock:InferenceProfileArn" = local.bedrock_profile_arns[name] } }
        }
      ],
    )
  })
}

# Shows the spend in AWS and stops nothing. The alerts are in the gateway's
# prometheusrule.yaml.
resource "aws_budgets_budget" "bedrock" {
  name         = "${local.name}-bedrock"
  tags         = local.tags
  budget_type  = "COST"
  limit_amount = "20"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "Service"
    values = ["Amazon Bedrock"]
  }
}

output "agentgateway_bedrock_role_arn" {
  value = aws_iam_role.agentgateway_bedrock.arn
}
