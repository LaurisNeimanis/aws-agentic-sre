# The CNI role's policy must be attached before the add-on association uses the role. A module-level depends_on would
# defer every data source inside the EKS module to apply time, which makes the plan fail, so the order is carried by the
# association's role ARN instead.
resource "terraform_data" "cni_policy_attached" {
  input      = aws_iam_role.pods["cni"].arn
  depends_on = [aws_iam_role_policy_attachment.cni]
}

# Trivy AVD-AWS-0039 (eks-encrypt-secrets): the cluster uses EKS default envelope encryption of all Kubernetes API data with
# an AWS-owned key (the accepted design: no customer-managed key to create, rotate or schedule for deletion). Trivy only
# recognises a customer-managed key. The ignores below are local to this module call.
#
# AVD-AWS-0104 (no-public-egress-sgr): the node security group keeps the module's HTTPS and DNS egress, which the worker
# needs through the NAT gateway for image pulls and AWS APIs. Pod egress is restricted separately by NetworkPolicy.
#
# AVD-AWS-0040 and -0041 (no-public-cluster-access, -to-cidr): the public endpoint exists only during the operator window
# (operator_public_cidr), is limited to one verified workstation /32, keeps IAM and Kubernetes authorization, and is off
# by default.
#trivy:ignore:AVD-AWS-0039
#trivy:ignore:AVD-AWS-0104
#trivy:ignore:AVD-AWS-0040
#trivy:ignore:AVD-AWS-0041
module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "21.30.2"

  name                = local.name
  kubernetes_version  = "1.37"
  service_ipv4_cidr   = "172.20.0.0/16"
  authentication_mode = "API"
  # Private access stays on. The public endpoint is on only while operator_public_cidr is set, and then only for
  # that one /32 (see the README for the return to private-only access).
  endpoint_public_access       = var.operator_public_cidr != ""
  endpoint_public_access_cidrs = var.operator_public_cidr != "" ? [var.operator_public_cidr] : []
  endpoint_private_access      = true
  # Workloads use Pod Identity, so the account-level IAM OIDC provider for IRSA is not created.
  enable_irsa       = false
  create_kms_key    = false
  encryption_config = null
  upgrade_policy    = { support_type = "STANDARD" }

  vpc_id                   = module.vpc.vpc_id
  subnet_ids               = module.vpc.private_subnets
  control_plane_subnet_ids = module.vpc.intra_subnets

  enabled_log_types                      = ["api", "audit", "authenticator", "controllerManager", "scheduler"]
  cloudwatch_log_group_retention_in_days = 7

  security_group_additional_rules = {
    operator = {
      description              = "Private operator session"
      protocol                 = "tcp"
      from_port                = 443
      to_port                  = 443
      type                     = "ingress"
      source_security_group_id = aws_security_group.operator.id
    }
  }

  access_entries = {
    # The owner's persistent principal is the cluster administrator (PoC access model). It signs in with temporary
    # `aws login` credentials, so no second role is needed. Investigator identities are separate and unchanged.
    admin = {
      principal_arn = var.operator_trusted_principal_arn
      policy_associations = {
        admin = {
          policy_arn   = "arn:${data.aws_partition.current.partition}:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
          access_scope = { type = "cluster" }
        }
      }
    }
  }

  addons = {
    eks-pod-identity-agent = {
      addon_version  = "v1.4.1-eksbuild.3"
      before_compute = true
    }
    vpc-cni = {
      addon_version  = "v1.23.3-eksbuild.2"
      before_compute = true
      pod_identity_association = [{
        role_arn        = terraform_data.cni_policy_attached.output
        service_account = "aws-node"
      }]
      configuration_values = jsonencode({
        enableNetworkPolicy = "true"
        env = {
          ENABLE_PREFIX_DELEGATION      = "true"
          WARM_PREFIX_TARGET            = "1"
          NETWORK_POLICY_ENFORCING_MODE = var.strict_network_policy ? "strict" : "standard"
        }
      })
    }
    coredns = {
      addon_version        = "v1.14.7-eksbuild.42"
      configuration_values = jsonencode({ replicaCount = 1 })
    }
    kube-proxy = {
      addon_version = "v1.37.0-eksbuild.45"
    }
  }

  eks_managed_node_groups = {
    system = {
      ami_type                       = "AL2023_ARM_64_STANDARD"
      ami_release_version            = "1.37.4-20261220"
      use_latest_ami_release_version = false
      instance_types                 = ["m7g.xlarge"]
      # Keep the one worker in the NAT gateway AZ.
      subnet_ids                 = [module.vpc.private_subnets[0]]
      min_size                   = 1
      max_size                   = 1
      desired_size               = 1
      iam_role_attach_cni_policy = false
      metadata_options = {
        http_endpoint               = "enabled"
        http_tokens                 = "required"
        http_put_response_hop_limit = 1
        instance_metadata_tags      = "disabled"
      }
      block_device_mappings = {
        root = {
          device_name = "/dev/xvda"
          ebs = {
            volume_type           = "gp3"
            volume_size           = 30
            encrypted             = true
            delete_on_termination = true
          }
        }
      }
    }
  }

}
