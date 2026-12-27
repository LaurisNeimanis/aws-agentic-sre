locals {
  partition = data.aws_partition.current.partition
  # Approved EU geographic inference profiles. Each profile routes only among its six EU destination Regions, and the
  # foundation-model ARNs of exactly those Regions are the second authorization the profile call needs.
  eu_regions   = ["eu-north-1", "eu-west-3", "eu-south-1", "eu-south-2", "eu-west-1", "eu-central-1"]
  profile_ids  = var.approved_inference_profiles
  model_ids    = [for id in local.profile_ids : trimprefix(id, "eu.")]
  profile_arns = [for id in local.profile_ids : "arn:${local.partition}:bedrock:${var.region}:${var.account_id}:inference-profile/${id}"]
  model_arns = flatten([
    for model in local.model_ids : [
      for region in local.eu_regions : "arn:${local.partition}:bedrock:${region}::foundation-model/${model}"
    ]
  ])
  identities = {
    cni   = { namespace = "kube-system", service_account = "aws-node" }
    agent = { namespace = "ai-agent", service_account = "holmes-holmes-service-account" }
  }
}

resource "aws_iam_role" "pods" {
  for_each = local.identities
  name     = "${local.name}-${each.key}"
  # An inline policy that Terraform does not manage (the emergency stop below) must not block the role's deletion.
  force_detach_policies = true
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Condition = {
        StringEquals = {
          "aws:SourceAccount"                         = var.account_id
          "aws:RequestTag/eks-cluster-name"           = local.name
          "aws:RequestTag/kubernetes-namespace"       = each.value.namespace
          "aws:RequestTag/kubernetes-service-account" = each.value.service_account
        }
      }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "cni" {
  role       = aws_iam_role.pods["cni"].name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonEKS_CNI_Policy"
}

resource "aws_eks_pod_identity_association" "workload" {
  for_each        = { for name, identity in local.identities : name => identity if name != "cni" }
  cluster_name    = module.eks.cluster_name
  namespace       = each.value.namespace
  service_account = each.value.service_account
  role_arn        = aws_iam_role.pods[each.key].arn
}

# The investigation role's only Bedrock permission. The profile statement is the entry gate: it allows the approved
# EU inference profiles only through this VPC's Bedrock endpoint. The foundation-model statement is the second
# authorization of a profile call and applies only on behalf of those profiles, so a direct call to a model is not
# allowed. The role has no other Bedrock action and cannot subscribe to a model.
resource "aws_iam_role_policy" "agent" {
  count  = var.enable_bedrock_invocation ? 1 : 0
  role   = aws_iam_role.pods["agent"].id
  name   = "invoke-approved-eu-profiles"
  policy = local.investigation_policy
}

locals {
  investigation_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Action    = "bedrock:InvokeModel"
        Resource  = local.profile_arns
        Condition = { StringEquals = { "aws:SourceVpce" = aws_vpc_endpoint.bedrock.id } }
      },
      {
        Effect    = "Allow"
        Action    = "bedrock:InvokeModel"
        Resource  = local.model_arns
        Condition = { StringEquals = { "bedrock:InferenceProfileArn" = local.profile_arns } }
      }
    ]
  })
}

# Emergency stop. Terraform deliberately neither creates nor manages it. An inline policy named "emergency-stop" with
# an explicit deny of bedrock:* overrides every allow, applies to credentials that were already issued and survives
# every plan and apply of this root, because no resource here owns it: reconciliation can neither add nor remove it.
# Only an explicit delete-role-policy (or destroying the role) lifts it. Apply and lift it with the AWS CLI (see the
# README). Removing the Pod Identity association alone does not revoke credentials a Pod already holds.
