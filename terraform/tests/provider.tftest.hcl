# Credential-free plan checks. Module internals are outside this policy test.
mock_provider "aws" {
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
}
mock_provider "awscc" {}
override_module {
  target = module.eks
  outputs = {
    cluster_name           = "synthetic"
    node_security_group_id = "sg-00000000000000000"
  }
}
override_module {
  target = module.vpc
  outputs = {
    vpc_id          = "vpc-00000000000000000"
    private_subnets = ["subnet-00000000000000000", "subnet-00000000000000001"]
  }
}
variables {
  account_id                     = "000000000000"
  region                         = "eu-north-1"
  operator_trusted_principal_arn = "arn:aws:iam::000000000000:role/synthetic"
}
# The enabled features decide what exists. One investigation identity and one model route (Bedrock).
run "defaults" {
  command = plan
  plan_options {
    target = [aws_iam_role.pods, aws_eks_pod_identity_association.workload, aws_iam_role_policy.agent, aws_iam_role_policy.telemetry_read, aws_vpc_endpoint.bedrock]
  }
  assert {
    condition     = toset(keys(aws_iam_role.pods)) == toset(["cni", "agent"]) && toset(keys(aws_eks_pod_identity_association.workload)) == toset(["agent"]) && aws_eks_pod_identity_association.workload["agent"].service_account == "holmes-holmes-service-account" && aws_eks_pod_identity_association.workload["agent"].namespace == "ai-agent"
    error_message = "The default plan has the CNI identity and one investigation identity, and nothing else."
  }
  assert {
    condition     = length(aws_iam_role_policy.agent) == 0 && length(aws_iam_role_policy.telemetry_read) == 0
    error_message = "Invocation and telemetry reads are off by default."
  }
  assert {
    condition     = aws_vpc_endpoint.bedrock.private_dns_enabled == true
    error_message = "The one model route creates its private endpoint."
  }
}
run "bedrock_invocation_is_scoped_to_the_approved_profiles" {
  command = plan
  variables {
    enable_bedrock_invocation   = true
    approved_inference_profiles = ["eu.anthropic.claude-haiku-5-5", "eu.anthropic.claude-sonnet-5-5", "eu.anthropic.claude-opus-5-5"]
  }
  plan_options {
    target = [aws_vpc_endpoint.bedrock, aws_iam_role_policy.agent]
  }
  override_resource {
    target          = aws_iam_role.pods["agent"]
    override_during = plan
    values          = { arn = "arn:aws:iam::000000000000:role/aws-agentic-sre-agent" }
  }
  override_resource {
    target          = aws_vpc_endpoint.bedrock
    override_during = plan
    values          = { id = "vpce-0000000000000000d" }
  }
  assert {
    condition     = jsondecode(aws_vpc_endpoint.bedrock.policy).Statement[0].Principal.AWS == "arn:aws:iam::000000000000:role/aws-agentic-sre-agent" && length(jsondecode(aws_vpc_endpoint.bedrock.policy).Statement) == 1 && length(jsondecode(aws_vpc_endpoint.bedrock.policy).Statement[0].Resource) == 3 + 18
    error_message = "The endpoint policy admits only the investigation role, for three profiles and their eighteen destination-Region model ARNs."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.agent[0].policy).Statement[0].Action == "bedrock:InvokeModel" && jsondecode(aws_iam_role_policy.agent[0].policy).Statement[0].Condition.StringEquals["aws:SourceVpce"] == "vpce-0000000000000000d" && toset(jsondecode(aws_iam_role_policy.agent[0].policy).Statement[0].Resource) == toset(["arn:aws:bedrock:eu-north-1:000000000000:inference-profile/eu.anthropic.claude-haiku-5-5", "arn:aws:bedrock:eu-north-1:000000000000:inference-profile/eu.anthropic.claude-sonnet-5-5", "arn:aws:bedrock:eu-north-1:000000000000:inference-profile/eu.anthropic.claude-opus-5-5"]) && alltrue([for arn in jsondecode(aws_iam_role_policy.agent[0].policy).Statement[1].Resource : can(regex("^arn:aws:bedrock:eu-(north-1|west-3|south-1|south-2|west-1|central-1)::foundation-model/anthropic\\.claude-(haiku|sonnet|opus)-5-5$", arn))])
    error_message = "The role invokes only the approved EU profiles through the private endpoint, and the models only on behalf of those profiles."
  }
}
run "telemetry_reads_follow_container_insights" {
  command = plan
  variables {
    enable_container_insights = true
  }
  plan_options {
    target = [aws_iam_role.pods, aws_iam_role_policy.telemetry_read]
  }
  assert {
    condition     = !anytrue([for s in jsondecode(aws_iam_role_policy.telemetry_read[0].policy).Statement : anytrue([for a in s.Action : !can(regex("^(logs|cloudwatch|eks):(Describe|Get|List|Filter|StartQuery|StopQuery)", a))])])
    error_message = "The telemetry policy contains no write action."
  }
  assert {
    condition     = alltrue([for arn in jsondecode(aws_iam_role_policy.telemetry_read[0].policy).Statement[0].Resource : can(regex("^arn:aws:logs:eu-north-1:000000000000:log-group:/aws/(containerinsights/aws-agentic-sre/(application|performance)|eks/aws-agentic-sre/cluster)(:\\*)?$", arn))])
    error_message = "Log events are readable only from the project's log groups."
  }
}
run "managed_trigger_needs_its_destination" {
  command = plan
  variables {
    enable_ops_agent          = true
    enable_container_insights = true
    ops_agent_trigger_enabled = true
  }
  expect_failures = [var.ops_agent_trigger_enabled]
}
run "managed_trigger_per_alarm_with_neutral_text" {
  command = plan
  variables {
    enable_ops_agent              = true
    enable_container_insights     = true
    enable_performance_alarm      = true
    ops_agent_api_destination_arn = "arn:aws:events:eu-north-1:000000000000:api-destination/ops-agent/00000000-0000-0000-0000-000000000000"
    ops_agent_trigger_enabled     = true
    ops_agent_trigger_alarms      = ["cpu"]
  }
  plan_options {
    target = [aws_cloudwatch_event_rule.checkout_alarm, aws_cloudwatch_event_target.ops_agent]
  }
  assert {
    condition     = aws_cloudwatch_event_rule.checkout_alarm["restart"].state == "DISABLED" && aws_cloudwatch_event_rule.checkout_alarm["cpu"].state == "ENABLED"
    error_message = "Only the named alarm starts the managed investigator."
  }
  assert {
    condition     = jsondecode(aws_cloudwatch_event_rule.checkout_alarm["cpu"].event_pattern).detail.alarmName == ["aws-agentic-sre-checkout-worker-cpu"] && jsondecode(aws_cloudwatch_event_rule.checkout_alarm["restart"].event_pattern).detail.alarmName == ["aws-agentic-sre-checkout-worker-restarts"]
    error_message = "Each rule matches its own alarm."
  }
  assert {
    condition     = !strcontains(aws_cloudwatch_event_target.ops_agent["cpu"].input_transformer[0].input_template, "restart") && strcontains(aws_cloudwatch_event_target.ops_agent["restart"].input_transformer[0].input_template, "restarted repeatedly")
    error_message = "The CPU alarm's text names its own symptom and never a restart."
  }
}
run "trigger_default_names_no_alarm" {
  # Enabling the trigger without naming an alarm is refused (the default list is empty).
  command = plan
  variables {
    enable_ops_agent              = true
    enable_container_insights     = true
    enable_performance_alarm      = true
    ops_agent_api_destination_arn = "arn:aws:events:eu-north-1:000000000000:api-destination/ops-agent/00000000-0000-0000-0000-000000000000"
    ops_agent_trigger_enabled     = true
  }
  expect_failures = [var.ops_agent_trigger_enabled]
}
run "trigger_names_exactly_one_alarm" {
  command = plan
  variables {
    enable_ops_agent              = true
    enable_container_insights     = true
    enable_performance_alarm      = true
    ops_agent_api_destination_arn = "arn:aws:events:eu-north-1:000000000000:api-destination/ops-agent/00000000-0000-0000-0000-000000000000"
    ops_agent_trigger_enabled     = true
    ops_agent_trigger_alarms      = ["restart", "cpu"]
  }
  expect_failures = [var.ops_agent_trigger_enabled]
}
run "cpu_trigger_needs_its_alarm" {
  command = plan
  variables {
    enable_ops_agent              = true
    enable_container_insights     = true
    ops_agent_api_destination_arn = "arn:aws:events:eu-north-1:000000000000:api-destination/ops-agent/00000000-0000-0000-0000-000000000000"
    ops_agent_trigger_enabled     = true
    ops_agent_trigger_alarms      = ["cpu"]
  }
  expect_failures = [var.ops_agent_trigger_enabled]
}
run "trigger_needs_container_insights" {
  command = plan
  variables {
    enable_ops_agent              = true
    ops_agent_api_destination_arn = "arn:aws:events:eu-north-1:000000000000:api-destination/ops-agent/00000000-0000-0000-0000-000000000000"
    ops_agent_trigger_enabled     = true
    ops_agent_trigger_alarms      = ["restart"]
  }
  expect_failures = [var.ops_agent_trigger_enabled]
}
run "managed_read_scope" {
  command = plan
  variables {
    enable_ops_agent          = true
    enable_container_insights = true
  }
  plan_options {
    target = [aws_iam_role_policy.ops_agent_read]
  }
  assert {
    condition = alltrue([for s in jsondecode(aws_iam_role_policy.ops_agent_read[0].policy).Statement :
    s.Resource != "*" || length(setintersection(toset(s.Action), toset(["logs:GetQueryResults", "logs:StartQuery", "logs:FilterLogEvents", "logs:GetLogEvents", "cloudwatch:DescribeAlarms", "cloudwatch:DescribeAlarmHistory"]))) == 0])
    error_message = "Every managed read that supports a resource is scoped to the project's log groups or alarms."
  }
}
run "trigger_alarms_are_known" {
  command = plan
  variables { ops_agent_trigger_alarms = ["memory"] }
  expect_failures = [var.ops_agent_trigger_alarms]
}
run "profile_allow_list_rejects_other_profiles" {
  command = plan
  variables { approved_inference_profiles = ["global.anthropic.claude-haiku-5-5"] }
  expect_failures = [var.approved_inference_profiles]
}
run "supplement_needs_the_ops_agent" {
  command = plan
  variables { ops_agent_read_networkpolicies = true }
  expect_failures = [var.ops_agent_read_networkpolicies]
}
run "performance_alarm_needs_container_insights" {
  command = plan
  variables { enable_performance_alarm = true }
  expect_failures = [var.enable_performance_alarm]
}
