terraform {
  required_version = "~> 1.14"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.75.0"
    }
    # Only the AWS Ops Agent resources (the Agent Space with its web-app configuration and the account association).
    # The aws provider (up to 6.75.0) has an Agent Space resource but no account association, so one provider carries both.
    awscc = {
      source  = "hashicorp/awscc"
      version = "1.112.0"
    }
  }

  # Supply the account-owned bucket, bucket region and a new key at init.
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]

  default_tags {
    tags = {
      Project   = "aws-agentic-sre"
      ManagedBy = "Terraform"
    }
  }
}

provider "awscc" {
  region = var.region
}

variable "account_id" {
  type        = string
  description = "Expected AWS account ID."
}

variable "region" {
  type        = string
  description = "Workload region. The Kubernetes manifests pin eu-north-1 (Bedrock endpoint name, model profile), so only that value is accepted."

  validation {
    condition     = var.region == "eu-north-1"
    error_message = "The manifests under gitops/ pin eu-north-1. Change them and the foundation together before accepting another Region."
  }
}

variable "operator_trusted_principal_arn" {
  type        = string
  description = "Persistent IAM principal (the owner's user or role, signed in with temporary credentials). It becomes the cluster administrator through an EKS access entry."
}

variable "operator_public_cidr" {
  type        = string
  default     = ""
  description = "Workstation public IPv4 as a /32. Empty keeps the API endpoint private only. Set it only for the operator window and clear it afterwards."

  validation {
    condition     = var.operator_public_cidr == "" || can(regex("^([0-9]{1,3}\\.){3}[0-9]{1,3}/32$", var.operator_public_cidr))
    error_message = "Use exactly one IPv4 address as a /32, or an empty string for private-only access."
  }
}

variable "enable_bedrock_invocation" {
  type        = bool
  default     = false
  description = "Attach the Bedrock invocation permission to the investigation role."
}

variable "approved_inference_profiles" {
  type        = list(string)
  default     = ["eu.anthropic.claude-haiku-5-5"]
  description = "The EU geographic inference profiles the Bedrock investigation roles may invoke. Selecting a profile here only permits it: the model list and MODEL in gitops/holmes/values.yaml decide which one is called."

  validation {
    condition = length(var.approved_inference_profiles) > 0 && length(distinct(var.approved_inference_profiles)) == length(var.approved_inference_profiles) && alltrue([
      for id in var.approved_inference_profiles : contains([
        "eu.anthropic.claude-haiku-4-5-20251001-v1:0", "eu.anthropic.claude-haiku-5-5", "eu.anthropic.claude-sonnet-5-5", "eu.anthropic.claude-opus-5-5"
      ], id)
    ])
    error_message = "Use distinct profiles from: Claude Haiku 4.5 (the historical default) and Claude Haiku 5.5, Sonnet 5.5 and Opus 5.5 on the EU geographic profiles. Another model needs its own validation, an allow-list change here and a matching entry in the model list (gitops/holmes/values.yaml). Global profiles can route outside the EU."
  }
}

data "aws_partition" "current" {}

variable "strict_network_policy" {
  type        = bool
  default     = false
  description = "Enable strict startup after the CoreDNS and Argo policies are installed, before adding workload Pods."
}

variable "enable_container_insights" {
  type        = bool
  default     = false
  description = "Install the CloudWatch Observability add-on (Container Insights) with its log groups and the checkout-worker restart alarm, and give the investigation role its read-only access to them. Apply only after the amazon-cloudwatch NetworkPolicies are synced."
}

variable "enable_ops_agent" {
  type        = bool
  default     = false
  description = "Create the AWS Ops Agent Agent Space, its read-only roles, the shop-namespace access entry and the alarm-to-webhook EventBridge rule. Directed actions stay off and no elevated role exists."
}

variable "ops_agent_api_destination_arn" {
  type        = string
  default     = ""
  description = "ARN of the EventBridge API destination that was created out of band with the Ops Agent webhook URL and bearer token. Empty keeps the alarm without an Ops Agent target. The credential is never an input of this root."

  validation {
    condition     = var.ops_agent_api_destination_arn == "" || can(regex("^arn:aws:events:[a-z0-9-]+:[0-9]{12}:api-destination/[A-Za-z0-9._-]+/[a-f0-9-]+$", var.ops_agent_api_destination_arn))
    error_message = "Use the API destination ARN, or an empty string."
  }
}

variable "ops_agent_trigger_enabled" {
  type        = bool
  default     = false
  description = "Enable the one EventBridge rule named in ops_agent_trigger_alarms, which starts an Ops Agent investigation when its checkout-worker alarm enters ALARM. The rules are created DISABLED. Switch one on only after the healthy alarm baseline; it needs a configured API destination, the Ops Agent and Container Insights."

  validation {
    condition     = !var.ops_agent_trigger_enabled || var.ops_agent_api_destination_arn != ""
    error_message = "A trigger needs its destination: set ops_agent_api_destination_arn before enabling it."
  }
  validation {
    condition     = !var.ops_agent_trigger_enabled || length(var.ops_agent_trigger_alarms) == 1
    error_message = "An enabled trigger names exactly one alarm in ops_agent_trigger_alarms: restart or cpu."
  }
  validation {
    condition     = !var.ops_agent_trigger_enabled || (var.enable_ops_agent && var.enable_container_insights)
    error_message = "An enabled trigger needs the Ops Agent and Container Insights, which provide its rule and alarm."
  }
  validation {
    condition     = !var.ops_agent_trigger_enabled || !contains(var.ops_agent_trigger_alarms, "cpu") || var.enable_performance_alarm
    error_message = "The cpu trigger needs its alarm: set enable_performance_alarm."
  }
}

variable "ops_agent_trigger_alarms" {
  type        = list(string)
  default     = []
  description = "The one alarm whose rule ops_agent_trigger_enabled switches on: restart or cpu. Empty by default, so enabling the trigger without naming an alarm is refused."

  validation {
    condition     = alltrue([for alarm in var.ops_agent_trigger_alarms : contains(["restart", "cpu"], alarm)])
    error_message = "Use restart and/or cpu."
  }
}

variable "ops_agent_read_networkpolicies" {
  type        = bool
  default     = false
  description = "Bind the Ops Agent access entry to the Kubernetes group that the shop Role grants read access to NetworkPolicies. The managed AmazonAIOpsAssistantPolicy documents ingresses but not NetworkPolicies. Enable it for a scenario whose evidence is a NetworkPolicy, which the standard investigator reads as well."

  validation {
    condition     = !var.ops_agent_read_networkpolicies || var.enable_ops_agent
    error_message = "The supplement binds the Ops Agent access entry, which needs enable_ops_agent."
  }
}

variable "enable_performance_alarm" {
  type        = bool
  default     = false
  description = "Add the checkout-worker CPU saturation alarm (Container Insights metric, no new collector) and let the Ops Agent rule match it."

  validation {
    condition     = !var.enable_performance_alarm || var.enable_container_insights
    error_message = "The alarm reads the Container Insights metric."
  }
}

