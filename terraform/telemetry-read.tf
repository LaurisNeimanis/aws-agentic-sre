# What the investigator may read through the hosted AWS MCP Server, which acts with the Pod's own credentials. The
# server calls AWS from AWS's side, so no VPC endpoint condition can apply, and its generic tools can call anything
# the role allows: this policy is the boundary. It is read-only and scoped to the project where the action supports
# a resource. Log events are readable only from the project's three log groups.
locals {
  log_groups = [
    "/aws/containerinsights/${local.name}/application",
    "/aws/containerinsights/${local.name}/performance",
    "/aws/eks/${local.name}/cluster",
  ]
  # Both ARN forms: the Service Authorization Reference uses either, by action.
  log_group_arns = flatten([for name in local.log_groups : [
    "arn:${local.partition}:logs:${var.region}:${var.account_id}:log-group:${name}",
    "arn:${local.partition}:logs:${var.region}:${var.account_id}:log-group:${name}:*",
  ]])
  cluster_arn = "arn:${local.partition}:eks:${var.region}:${var.account_id}:cluster/${local.name}"
}

resource "aws_iam_role_policy" "telemetry_read" {
  count = var.enable_container_insights ? 1 : 0
  role  = aws_iam_role.pods["agent"].id
  name  = "read-project-telemetry"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadProjectLogs"
        Effect = "Allow"
        Action = [
          "logs:DescribeLogStreams", "logs:FilterLogEvents", "logs:GetLogEvents", "logs:GetLogGroupFields",
          "logs:StartQuery", "logs:GetQueryResults",
        ]
        Resource = local.log_group_arns
      },
      {
        # No resource scope exists for these, or listing requires none: names, settings, metrics and alarms.
        Sid    = "ListAndReadMetricsAndAlarms"
        Effect = "Allow"
        Action = [
          "logs:DescribeLogGroups", "logs:StopQuery",
          "cloudwatch:GetMetricData", "cloudwatch:GetMetricStatistics", "cloudwatch:ListMetrics",
          "cloudwatch:DescribeAlarms", "cloudwatch:DescribeAlarmHistory",
          "eks:ListClusters",
        ]
        Resource = "*"
      },
      {
        Sid    = "DescribeProjectCluster"
        Effect = "Allow"
        Action = ["eks:DescribeCluster", "eks:ListNodegroups", "eks:DescribeNodegroup"]
        Resource = [
          local.cluster_arn,
          "arn:${local.partition}:eks:${var.region}:${var.account_id}:nodegroup/${local.name}/*",
        ]
      },
    ]
  })
}
