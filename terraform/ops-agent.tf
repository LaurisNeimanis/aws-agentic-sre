# AWS Ops Agent: one Agent Space in the cluster's Region that reads the shop namespace and the project's own logs and
# metrics. It has no directed actions and no elevated role. The webhook, its bearer token and the EventBridge connection
# are created by hand and never pass through this root (see OPS-AGENT.md).
locals {
  agent_space_arn_pattern = "arn:${local.partition}:aidevops:${var.region}:${var.account_id}:agentspace/*"
}

data "aws_iam_policy_document" "ops_agent_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["aidevops.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = [local.agent_space_arn_pattern]
    }
  }
}

resource "aws_iam_role" "ops_agent" {
  count              = var.enable_ops_agent ? 1 : 0
  name               = "${local.name}-ops-agent"
  description        = "Read-only investigation role of the AWS Ops Agent Agent Space. Narrowed from AIDevOpsAgentAccessPolicy."
  assume_role_policy = data.aws_iam_policy_document.ops_agent_trust.json
}

# Every read action that supports a resource is scoped to the project: the log reads, queries and query results to the
# two project log groups, the alarm reads to the two project alarms. The remaining actions accept no resource (Service
# Authorization Reference, accessed 2026-12-13) and keep "*", an accepted and documented exposure: logs:DescribeLogGroups
# and logs:DescribeQueries enumerate the account's log group names and query metadata in the Region, logs:StopQuery can
# stop a query by identifier, cloudwatch:DescribeAlarmsForMetric lists the alarms of any metric, and the metric reads
# (GetMetricData and ListMetrics accept only an optional dataset resource) read any metric of the Region. None returns
# log events or query results outside the project groups. Positive and negative access is verified live with the role.
resource "aws_iam_role_policy" "ops_agent_read" {
  count = var.enable_ops_agent ? 1 : 0
  role  = aws_iam_role.ops_agent[0].id
  name  = "read-this-project"
  policy = templatefile("${path.module}/ops-agent-read-policy.json", {
    partition  = local.partition
    region     = var.region
    account_id = var.account_id
    cluster    = local.name
  })
}

# The web application role. The AWS-managed policy is scoped to the Agent Space by a principal tag. It carries two
# actions that are not reads (secretsmanager:CreateSecret and the support case calls), accepted as AWS's own definition.
resource "aws_iam_role" "ops_agent_webapp" {
  count = var.enable_ops_agent ? 1 : 0
  name  = "${local.name}-ops-agent-webapp"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Principal = { Service = "aidevops.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.account_id }
        ArnLike      = { "aws:SourceArn" = local.agent_space_arn_pattern }
      }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ops_agent_webapp" {
  count      = var.enable_ops_agent ? 1 : 0
  role       = aws_iam_role.ops_agent_webapp[0].name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AIDevOpsOperatorAppAccessPolicy"
}

resource "awscc_devopsagent_agent_space" "this" {
  count       = var.enable_ops_agent ? 1 : 0
  name        = local.name
  description = "Incident investigation for the aws-agentic-sre EKS cluster."
  operator_app = {
    iam = { operator_app_role_arn = aws_iam_role.ops_agent_webapp[0].arn }
  }
  preferences = { elevated_actions_enabled = false }
}

resource "awscc_devopsagent_association" "account" {
  count          = var.enable_ops_agent ? 1 : 0
  agent_space_id = awscc_devopsagent_agent_space.this[0].agent_space_id
  service_id     = "aws"
  configuration = {
    aws = {
      account_id         = var.account_id
      account_type       = "monitor"
      assumable_role_arn = aws_iam_role.ops_agent[0].arn
    }
  }
}

# Kubernetes read access through the native access entry, limited to the shop namespace.
#
# The managed access policy documents read access to ingresses but not to NetworkPolicies. A scenario whose evidence is a
# NetworkPolicy would then be unequal. ops_agent_read_networkpolicies binds the entry to a Kubernetes group that the shop
# Role grants that one read (gitops/shop-supplement), the same read the standard investigator holds.
resource "aws_eks_access_entry" "ops_agent" {
  count             = var.enable_ops_agent ? 1 : 0
  cluster_name      = module.eks.cluster_name
  principal_arn     = aws_iam_role.ops_agent[0].arn
  type              = "STANDARD"
  kubernetes_groups = var.ops_agent_read_networkpolicies ? ["aws-agentic-sre-ops-agent-supplement"] : []
}

resource "aws_eks_access_policy_association" "ops_agent" {
  count         = var.enable_ops_agent ? 1 : 0
  cluster_name  = module.eks.cluster_name
  principal_arn = aws_iam_role.ops_agent[0].arn
  policy_arn    = "arn:${local.partition}:eks::aws:cluster-access-policy/AmazonAIOpsAssistantPolicy"
  access_scope {
    type       = "namespace"
    namespaces = [local.shop_ns]
  }
  depends_on = [aws_eks_access_entry.ops_agent]
}

# Alarm to webhook: one rule and one target per alarm, so each carries its own neutral text. A rule matches its alarm
# entering ALARM from OK. The target is the API destination created by hand, and a rule is enabled only with a
# destination (variable validation) and only for the alarm named in ops_agent_trigger_alarms.
# The incident identifier is built from the EventBridge event ID: every alarm transition is its own incident, and a retried
# delivery of one event carries the same identifier. Whether the service deduplicates it is not verified. The text names the symptom of its alarm only, never a cause.
locals {
  ops_agent_alarms = merge(
    { restart = { name = local.alarm_name, symptom = "restarted repeatedly" } },
    var.enable_performance_alarm ? { cpu = { name = local.perf_alarm_name, symptom = "uses CPU near its limit" } } : {}
  )
}

moved {
  from = aws_cloudwatch_event_rule.checkout_alarm[0]
  to   = aws_cloudwatch_event_rule.checkout_alarm["restart"]
}
moved {
  from = aws_cloudwatch_event_target.ops_agent[0]
  to   = aws_cloudwatch_event_target.ops_agent["restart"]
}

resource "aws_cloudwatch_event_rule" "checkout_alarm" {
  for_each    = var.enable_ops_agent && var.enable_container_insights ? local.ops_agent_alarms : {}
  name        = each.key == "restart" ? "${local.name}-checkout-alarm-to-ops-agent" : "${local.name}-checkout-${each.key}-alarm-to-ops-agent"
  description = "Start one Ops Agent investigation when the checkout-worker ${each.key} alarm fires."
  state       = var.ops_agent_trigger_enabled && contains(var.ops_agent_trigger_alarms, each.key) ? "ENABLED" : "DISABLED"
  event_pattern = jsonencode({
    source        = ["aws.cloudwatch"]
    "detail-type" = ["CloudWatch Alarm State Change"]
    detail = {
      alarmName     = [each.value.name]
      state         = { value = ["ALARM"] }
      previousState = { value = ["OK"] }
    }
  })
}

resource "aws_iam_role" "invoke_ops_agent" {
  count = var.enable_ops_agent && var.ops_agent_api_destination_arn != "" ? 1 : 0
  name  = "${local.name}-invoke-ops-agent"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "events.amazonaws.com" }
      Condition = { StringEquals = { "aws:SourceAccount" = var.account_id } }
    }]
  })
}

resource "aws_iam_role_policy" "invoke_ops_agent" {
  count = var.enable_ops_agent && var.ops_agent_api_destination_arn != "" ? 1 : 0
  role  = aws_iam_role.invoke_ops_agent[0].id
  name  = "invoke-one-destination"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "events:InvokeApiDestination"
      Resource = var.ops_agent_api_destination_arn
    }]
  })
}

resource "aws_cloudwatch_event_target" "ops_agent" {
  for_each = var.enable_ops_agent && var.enable_container_insights && var.ops_agent_api_destination_arn != "" ? local.ops_agent_alarms : {}
  rule     = aws_cloudwatch_event_rule.checkout_alarm[each.key].name
  arn      = var.ops_agent_api_destination_arn
  role_arn = aws_iam_role.invoke_ops_agent[0].arn

  retry_policy {
    maximum_retry_attempts       = 2
    maximum_event_age_in_seconds = 300
  }

  input_transformer {
    input_paths = {
      id    = "$.id"
      time  = "$.time"
      alarm = "$.detail.alarmName"
    }
    input_template = <<-EOT
      {"eventType":"incident","incidentId":"shop-checkout-worker-<id>","action":"created","priority":"HIGH","title":"CloudWatch alarm <alarm> is in ALARM","description":"Pod checkout-worker-0 in namespace shop of EKS cluster aws-agentic-sre ${each.value.symptom}.","timestamp":"<time>","service":"checkout-worker"}
    EOT
  }
}

output "ops_agent" {
  value = var.enable_ops_agent ? {
    agent_space_id        = awscc_devopsagent_agent_space.this[0].agent_space_id
    agent_role_arn        = aws_iam_role.ops_agent[0].arn
    operator_app_role_arn = aws_iam_role.ops_agent_webapp[0].arn
    alarm_name            = local.alarm_name
  } : null
}
