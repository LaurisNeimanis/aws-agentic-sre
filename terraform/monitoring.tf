# Container Insights. The restart metric drives the alarm and the pod logs give the AWS Ops Agent a second evidence source.
# Metrics and the performance log group are cluster-wide (the add-on cannot narrow them). Log collection is restricted to the
# shop namespace, the host and dataplane streams are off, the two log groups are created here with a short retention, and
# the add-on's role is limited to those groups.
locals {
  insights_groups = ["application", "performance"]
  shop_pod        = "checkout-worker-0"
  shop_ns         = "shop"
  alarm_name      = "${local.name}-checkout-worker-restarts"
}

resource "aws_cloudwatch_log_group" "insights" {
  for_each          = var.enable_container_insights ? toset(local.insights_groups) : toset([])
  name              = "/aws/containerinsights/${local.name}/${each.key}"
  retention_in_days = 3
}

resource "aws_iam_role" "cloudwatch_agent" {
  count = var.enable_container_insights ? 1 : 0
  name  = "${local.name}-cloudwatch-agent"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Principal = { Service = "pods.eks.amazonaws.com" }
      Condition = {
        StringEquals = {
          "aws:SourceAccount"                         = var.account_id
          "aws:RequestTag/eks-cluster-name"           = local.name
          "aws:RequestTag/kubernetes-namespace"       = "amazon-cloudwatch"
          "aws:RequestTag/kubernetes-service-account" = "cloudwatch-agent"
        }
      }
    }]
  })
}

# A narrowed form of CloudWatchAgentServerPolicy. PutMetricData accepts no resource ARN, so it is limited by namespace.
# If the add-on needs more, the managed policy is the documented fallback and is a reviewed decision, not a silent widening.
resource "aws_iam_role_policy" "cloudwatch_agent" {
  count = var.enable_container_insights ? 1 : 0
  role  = aws_iam_role.cloudwatch_agent[0].id
  name  = "container-insights-write"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "MetricsToContainerInsightsOnly"
        Effect    = "Allow"
        Action    = "cloudwatch:PutMetricData"
        Resource  = "*"
        Condition = { StringEquals = { "cloudwatch:namespace" = "ContainerInsights" } }
      },
      {
        Sid      = "ProjectLogGroupsWrite"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
        Resource = [for g in local.insights_groups : "arn:${local.partition}:logs:${var.region}:${var.account_id}:log-group:/aws/containerinsights/${local.name}/${g}:*"]
      },
      {
        Sid      = "NodeTags"
        Effect   = "Allow"
        Action   = ["ec2:DescribeTags"]
        Resource = "*"
      }
    ]
  })
}

# Every capability the 8.x add-on enables by default is stated here. Only legacy Container Insights (the restart metric) and the
# shop-only Fluent Bit input are on. Application Signals (operator auto-instrumentation), the OTLP endpoint (host ports 4317 and
# 4318 on every node), OTEL Container Insights, ServiceMonitor and PodMonitor scraping, and the accelerator exporters stay off.
# Keys were checked against `aws eks describe-addon-configuration` for v8.0.1-eksbuild.1 (top-level additionalProperties false).
locals {
  cw_addon_config = {
    containerInsights     = { enabled = true }
    applicationSignals    = { enabled = false }
    otelContainerInsights = { enabled = false }
    otelPrometheusMonitor = { enabled = false }
    otlp                  = { enabled = false }
    dcgmExporter          = { enabled = false }
    neuronMonitor         = { enabled = false }
    kubeStateMetrics      = { enabled = false }
    nodeExporter          = { enabled = false }
    manager = {
      applicationSignals = { autoMonitor = { monitorAllServices = false } }
    }
    containerLogs = {
      enabled = true
      fluentBit = {
        config = {
          extraFiles = {
            # The upstream default with one input: only the shop namespace is read, with no self-logs. Pod association is dropped: it
            # needs the node agent's Service on port 4311, which exists only with OTLP or Application Signals, both off here.
            "application-log.conf" = <<-EOT
            [INPUT]
              Name                tail
              Tag                 application.*
              Path                /var/log/containers/*_${local.shop_ns}_*.log
              multiline.parser    docker, cri
              DB                  /var/fluent-bit/state/flb_container.db
              Mem_Buf_Limit       5MB
              Skip_Long_Lines     On
              Refresh_Interval    10
              Rotate_Wait         30
              storage.type        filesystem
              Read_from_Head      $${READ_FROM_HEAD}

            [FILTER]
              Name                kubernetes
              Match               application.*
              Kube_URL            https://kubernetes.default.svc:443
              Kube_Tag_Prefix     application.var.log.containers.
              Merge_Log           On
              Merge_Log_Key       log_processed
              K8S-Logging.Parser  On
              K8S-Logging.Exclude Off
              Labels              Off
              Annotations         Off
              Use_Kubelet         On
              Kubelet_Port        10250
              Buffer_Size         0

            [OUTPUT]
              Name                cloudwatch_logs
              Match               application.*
              region              $${AWS_REGION}
              log_group_name      /aws/containerinsights/$${CLUSTER_NAME}/application
              log_stream_prefix   $${HOST_NAME}-
              auto_create_group   false
              extra_user_agent    container-insights
          EOT
            "dataplane-log.conf"   = ""
            "host-log.conf"        = ""
          }
        }
      }
    }
  }
}

resource "aws_eks_addon" "cloudwatch_observability" {
  count                       = var.enable_container_insights ? 1 : 0
  cluster_name                = module.eks.cluster_name
  addon_name                  = "amazon-cloudwatch-observability"
  addon_version               = "v8.0.1-eksbuild.1"
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "PRESERVE"

  pod_identity_association {
    role_arn        = aws_iam_role.cloudwatch_agent[0].arn
    service_account = "cloudwatch-agent"
  }

  configuration_values = jsonencode(local.cw_addon_config)

  depends_on = [aws_cloudwatch_log_group.insights, aws_iam_role_policy.cloudwatch_agent]
}

# The alarm exists on its own: no action, no AI dependency. The metric is the number of restarts in each collection interval
# (measured: a healthy Pod reports 0, a crash-looping Pod reports 1 a minute while its restart count climbs), not a cumulative
# count. One restart in a minute therefore breaches, and ten evaluation periods keep the alarm in ALARM through the growing
# CrashLoopBackOff gaps (up to five minutes), so one incident raises one OK to ALARM transition. The alarm returns to OK
# after ten quiet minutes. Missing data counts as healthy. The description is what both investigators read, so it states the
# symptom and nothing else.
resource "aws_cloudwatch_metric_alarm" "checkout_restarts" {
  count               = var.enable_container_insights ? 1 : 0
  alarm_name          = local.alarm_name
  alarm_description   = "Pod ${local.shop_pod} in namespace ${local.shop_ns} restarted its container."
  namespace           = "ContainerInsights"
  metric_name         = "pod_number_of_container_restarts"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 10
  datapoints_to_alarm = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  dimensions = {
    ClusterName = module.eks.cluster_name
    Namespace   = local.shop_ns
    PodName     = local.shop_pod
  }
}

# Performance degradation, no restart. The worker runs with a CPU limit, so a CPU-bound batch is throttled and the share of
# the limit that the Pod uses rises to its ceiling. Container Insights already collects the metric (no new collector). A
# healthy worker stays far below it. The description states the symptom only.
locals {
  perf_alarm_name = "${local.name}-checkout-worker-cpu"
}

resource "aws_cloudwatch_metric_alarm" "checkout_cpu" {
  count               = var.enable_performance_alarm && var.enable_container_insights ? 1 : 0
  alarm_name          = local.perf_alarm_name
  alarm_description   = "Pod ${local.shop_pod} in namespace ${local.shop_ns} is using nearly all of its CPU limit."
  namespace           = "ContainerInsights"
  metric_name         = "pod_cpu_utilization_over_pod_limit"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 3
  threshold           = 80
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  dimensions = {
    ClusterName = module.eks.cluster_name
    Namespace   = local.shop_ns
    PodName     = local.shop_pod
  }
}
