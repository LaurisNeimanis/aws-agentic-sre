locals {
  name      = "aws-agentic-sre"
  azs       = ["${var.region}a", "${var.region}b"]
  api_cidrs = ["10.76.32.0/27", "10.76.32.32/27"]
  bedrock_ips = {
    (local.azs[0]) = "10.76.0.10"
    (local.azs[1]) = "10.76.16.10"
  }
}

# Trivy AVD-AWS-0178 (vpc flow logs): flow logs are not enabled. The environment is short-lived and audit and authenticator
# logs plus CloudTrail cover the investigation evidence. Enable them in the VPC module if the environment becomes long-lived.
#trivy:ignore:AVD-AWS-0178
module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "6.9.0"

  name            = local.name
  cidr            = "10.76.0.0/16"
  azs             = local.azs
  private_subnets = ["10.76.0.0/20", "10.76.16.0/20"]
  intra_subnets   = local.api_cidrs
  public_subnets  = ["10.76.34.0/27", "10.76.34.32/27"]

  enable_nat_gateway      = true
  single_nat_gateway      = true
  map_public_ip_on_launch = false
  enable_dns_support      = true
  enable_dns_hostnames    = true

  manage_default_route_table    = false
  manage_default_network_acl    = false
  manage_default_security_group = false
}

resource "aws_security_group" "operator" {
  name        = "${local.name}-operator"
  description = "Private operator session. No inbound access."
  vpc_id      = module.vpc.vpc_id
}

# Trivy AVD-AWS-0104: the operator session (a CloudShell VPC environment or a bastion) needs HTTPS to AWS APIs and package
# sources. The group has no inbound rule.
#trivy:ignore:AVD-AWS-0104
resource "aws_vpc_security_group_egress_rule" "operator_https" {
  security_group_id = aws_security_group.operator.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_security_group" "bedrock" {
  name        = "${local.name}-bedrock"
  description = "Private Bedrock Runtime endpoint"
  vpc_id      = module.vpc.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "bedrock" {
  security_group_id            = aws_security_group.bedrock.id
  referenced_security_group_id = module.eks.node_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_vpc_endpoint" "bedrock" {
  vpc_id              = module.vpc.vpc_id
  service_name        = "com.amazonaws.${var.region}.bedrock-runtime"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = module.vpc.private_subnets
  security_group_ids  = [aws_security_group.bedrock.id]

  dynamic "subnet_configuration" {
    for_each = local.bedrock_ips
    content {
      subnet_id = module.vpc.private_subnets[index(local.azs, subnet_configuration.key)]
      ipv4      = subnet_configuration.value
    }
  }

  # Only the investigation role may use this endpoint, and only for the approved profiles. Converse and InvokeModel
  # both authorize as bedrock:InvokeModel. The endpoint carries no other principal, action or model.
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = aws_iam_role.pods["agent"].arn }
      Action    = "bedrock:InvokeModel"
      Resource  = concat(local.profile_arns, local.model_arns)
    }]
  })
}
