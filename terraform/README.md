# Terraform foundation

This Terraform root owns one private IPv4 EKS 1.37 cluster in Stockholm, one
AL2023 ARM64 managed worker, a private Bedrock Runtime endpoint, the Pod Identity
roles of the CNI and the HolmesGPT server, and, on request,
Container Insights and the AWS Ops Agent Agent Space. It owns no database and no
storage: the server needs no persistent volume and calls Bedrock directly. Use a new
key in the account's existing encrypted, versioned state bucket. The AWS provider
checks the account and the S3 backend uses native lockfiles.

The commands to apply, operate and destroy this root are in the [operations guide](../docs/operations.md). This page
describes the inputs and the design.

The operator principal (signed in with temporary `aws login` credentials) becomes the cluster administrator; confirm that
it can be recovered independently. Before applying, check the Availability Zones, VPC and service ranges and endpoint
addresses in the plan, and apply exactly the reviewed plan with the repository lock file.

| Input | Default | Effect |
| --- | --- | --- |
| `strict_network_policy` | `false` | Strict VPC CNI startup enforcement, enabled by a separately reviewed plan |
| `approved_inference_profiles` | `["eu.anthropic.claude-haiku-5-5"]` | The EU geographic profiles the role may invoke. Accepted: Haiku 4.5 (`eu.anthropic.claude-haiku-4-5-20251001-v1:0`), Haiku 5.5, Sonnet 5.5 and Opus 5.5 (`eu.anthropic.claude-{haiku,sonnet,opus}-5-5`). Another model needs its own validation, an allow-list change here and a matching change in the model list (`gitops/holmes/values.yaml`). See [model prerequisites](#model-prerequisites-and-behaviour) |
| `account_id`, `region` | none | The expected account (the provider refuses another) and `eu-north-1`, the only accepted Region: the manifests pin it |
| `operator_trusted_principal_arn` | none | Persistent principal that becomes the cluster administrator: one EKS Access Entry with `AmazonEKSClusterAdminPolicy` (cluster scope). It is also the identity that applies and lifts the emergency stop. In an organization, use an Identity Center permission-set role here |
| `operator_public_cidr` | `""` | Workstation public IPv4 `/32` for the temporary public endpoint. Empty means private only |
| `enable_container_insights`, `enable_ops_agent`, `ops_agent_api_destination_arn` | `false`, `false`, `""` | Container Insights and the automated alarm-to-investigation scenario. Container Insights also attaches the investigator's [read policy](telemetry-read.tf): log events of the three project log groups, metrics, alarms and the cluster's description, used through the hosted AWS MCP Server. See [OPS-AGENT.md](OPS-AGENT.md) |
| `ops_agent_trigger_enabled` | `false` | Switches the one alarm rule named in `ops_agent_trigger_alarms` from `DISABLED` to `ENABLED`. Refused without `ops_agent_api_destination_arn`, the Ops Agent and Container Insights. Set only after the access checks and the alarm baseline. See [OPS-AGENT.md](OPS-AGENT.md) |
| `ops_agent_trigger_alarms` | `[]` | One EventBridge rule exists per alarm (`restart`, and `cpu` with `enable_performance_alarm`), each with a neutral description. An enabled trigger names exactly one existing alarm: `["restart"]` or `["cpu"]` (`cpu` needs `enable_performance_alarm`) |
| `ops_agent_read_networkpolicies` | `false` | Binds the Ops Agent access entry to the Kubernetes group to which the `ops-agent-supplement` Role grants reads of NetworkPolicies, Endpoints and EndpointSlices, which the investigator has and the managed access policy does not document. Render it with `gitops/shop-supplement` |
| `enable_performance_alarm` | `false` | Adds an alarm on the Container Insights CPU-over-limit metric for the performance scenario and its own Ops Agent rule |
| `enable_bedrock_invocation` | `false` | Attach the investigator role's Bedrock permissions (`bedrock:InvokeModel` on the approved profiles and their foundation models, through the private endpoint). The private Bedrock Runtime endpoint (security group and rule included) always exists; this switch adds only the permission |

## Network and bootstrap design

- The Kubernetes version, the AMI release and every add-on version are pinned in `eks.tf`. The worker's gp3 root disk is
  encrypted. The node role carries no application permissions; the CNI uses its own role.
- Private endpoint access stays on. The public endpoint admits only `operator_public_cidr` and is off when that is empty;
  the operator subnet and security group outputs support CloudShell VPC access as the fallback. AWS keeps the previous
  CIDR list in the cluster's settings while the public endpoint is off, so a later plan can show one harmless in-place
  update to `public_access_cidrs`.
- There is one worker and one NAT gateway, so an interruption of either stops the deployment.
- The worker uses the NAT gateway for image pulls, HTTPS Git access and managed add-on dependencies. The NAT route does not
  grant workload egress; NetworkPolicy does.
- Strict network policy is enabled by a separate plan, after the CoreDNS and Argo CD policies exist, so that managed
  CoreDNS can start. In strict mode a Pod that no NetworkPolicy selects has no network at all, so every workload namespace
  needs its default-deny and allow policies in Git.
- Bedrock Runtime uses private DNS and two assigned interface addresses. The server
  (`ai-agent/holmes-holmes-service-account`) has its own Pod Identity association.

## Model access

The investigation role has one Bedrock permission, `bedrock:InvokeModel`, which
Converse also uses:

- On the approved EU inference profile, only through this VPC's Bedrock
  endpoint (`aws:SourceVpce`).
- On the foundation models of those profiles in their six EU destination Regions,
  only on behalf of those profiles (`bedrock:InferenceProfileArn`), so a direct
  call to a model is not allowed.

The endpoint policy admits the same role, action and resources and no other
principal. The role has no streaming, listing, batch or marketplace action and
cannot use a global profile or a non-EU Region. An IAM policy simulation evaluates
the document only: it does not show how Bedrock populates `aws:SourceVpce` for the
internal cross-Region hop of an EU profile.

Pod Identity delivers its credentials to every container of the Pod, and gives no per-container opt-out. The role is the boundary:
it is limited to the approved profiles and to the endpoint.

### Spend bound and emergency stop

Removing a Pod Identity association does not revoke credentials a Pod already holds, so model access is stopped by an
explicit IAM deny. It also applies to credentials already issued, once IAM has propagated it: in live testing it refused
calls from a running Pod, and lifting it restored them.

The deny document is [`emergency-stop.json`](emergency-stop.json) and refuses every Bedrock action. Write no other document
under the policy name `emergency-stop`: it would replace the deny. The
[operations guide](../docs/operations.md#emergency-stop) has the commands, the propagation behaviour and the timer. The
stop does not wait for GitOps reconciliation.

Terraform does not manage this policy, so a plan or apply can neither add it nor restore access by removing it. The
role's other inline policy (`invoke-approved-eu-profiles`) is a separate resource: changing it never touches the deny.
Destroying the role removes both (`force_detach_policies`).

HolmesGPT's own settings limit model use: `MAX_STEPS` (40 model calls a request, not exercised in server mode), a
200,000-token context and the model's output reserve. There is no request guard, request quota or provider-side spending
cap, and the applied Bedrock quotas (millions of tokens a minute) are not a useful bound. What bounds spend is attendance,
the evaluation runner's cost stop, `enable_bedrock_invocation` (off by default) and the emergency stop, with Bedrock's
CloudWatch metrics as the independent record (`scripts/reconcile_bedrock_usage.py`). List prices of the EU profiles (USD
per million tokens, input/output, accessed 2026-12-13): Haiku 5.5 0.11/0.55, Sonnet 5.5 2.20/11.00. Haiku 5.5 costs five
times as much for a request above 100,000 input tokens. Observed costs are in the
[evaluation report](../docs/evaluation.md#duration-and-cost).

### Model prerequisites and behaviour

- A model whose applied token quota is 0 is refused as "not available for this account", whatever its default quota says.
- An Anthropic model needs the account's use-case form and a completed AWS Marketplace subscription, which a principal
  with Marketplace permissions must trigger. Without it the workload role gets "Your AWS Marketplace subscription for this
  model cannot be completed", and it must never receive those permissions.
- A change of the approved profiles edits both the role policy and the Bedrock endpoint policy. The endpoint policy takes
  some time to apply: until then calls fail with "no VPC endpoint policy allows the action".
- Prompt caching is on: cache-write tokens dominate the cost of a Claude investigation (USD 0.1375 per million for Haiku
  5.5 below 100,000 input tokens). The `AWS/Bedrock` metrics `CacheWriteInputTokenCount` and `CacheReadInputTokenCount`
  report them.

The checks and the order of a model window are in the [operations guide](../docs/operations.md#5-check-before-the-first-model-call).

## Teardown

Destroying the root also removes the cluster's log group (seven-day retention) and the Container Insights log groups
(three days), so copy anything you need first. Never empty the Terraform state bucket. The destroy plan and the leftover
check are in the [operations guide](../docs/operations.md#teardown).
