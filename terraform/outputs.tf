output "cluster_name" {
  value = module.eks.cluster_name
}

output "operator_network" {
  value = {
    vpc_id            = module.vpc.vpc_id
    subnet_id         = module.vpc.private_subnets[0]
    security_group_id = aws_security_group.operator.id
  }
}

output "ai_foundation" {
  value = {
    region              = var.region
    api_cidrs           = local.api_cidrs
    api_service_cidr    = "172.20.0.1/32"
    bedrock_cidrs       = [for ip in values(local.bedrock_ips) : "${ip}/32"]
    bedrock_endpoint_id = aws_vpc_endpoint.bedrock.id
    agent_role_arn      = aws_iam_role.pods["agent"].arn
    bedrock_profiles    = local.profile_ids
  }
}
