# AWS Ops Agent investigation of the checkout-worker alarm

> Optional and off by default. This path is not validated with the current release.

One CloudWatch alarm on the restarts of `shop/checkout-worker-0` starts one AWS Ops Agent investigation. The CloudWatch alarm exists on its own, with no
action and no dependency on the AI service. The investigation, its root cause, evidence and recommendations are read in the
Ops Agent web application or with `aws devops-agent` (journal records). No SNS, email, Slack or Teams integration is
implemented.

```mermaid
%%{init: {"look": "classic", "flowchart": {"rankSpacing": 36, "nodeSpacing": 28, "wrappingWidth": 280, "subGraphTitleMargin": {"top": 4, "bottom": 16}}}}%%
flowchart TB
  subgraph tel["Telemetry and alarm"]
    F["checkout-worker StatefulSet<br/>namespace shop"] -.-> CI["Container Insights<br/>restart metric, namespace logs"]
    CI -.-> A["CloudWatch alarm<br/>no action"]
  end
  subgraph trg["Trigger"]
    R["EventBridge rule<br/>one alarm, OK to ALARM"] --> D["API destination<br/>created by hand"]
    D --> W["Ops Agent webhook<br/>created by hand"]
  end
  subgraph agt["AWS Ops Agent"]
    S["Agent Space<br/>eu-north-1"]
    S -->|"#nbsp;#nbsp;read-only#nbsp;#nbsp;<br/>#nbsp;#nbsp;Access Entry#nbsp;#nbsp;"| K["Kubernetes API<br/>namespace shop"]
    S -->|"#nbsp;#nbsp;narrowed#nbsp;#nbsp;<br/>#nbsp;#nbsp;read policy#nbsp;#nbsp;"| C["Project log groups,<br/>metrics and alarm"]
    S --> Web["Web app and<br/>CLI journal"]
  end
  tel -->|"#nbsp;#nbsp;alarm state change#nbsp;#nbsp;"| trg
  trg -->|"#nbsp;#nbsp;webhook call#nbsp;#nbsp;"| agt
  classDef agent fill:#1f6feb,stroke:#0b4fa8,stroke-width:1px,color:#ffffff
  classDef source fill:#0f766e,stroke:#0a4f4a,stroke-width:1px,color:#ffffff
  classDef workload fill:#9a6700,stroke:#6b4700,stroke-width:1px,color:#ffffff
  classDef neutral fill:#5b6570,stroke:#3d444d,stroke-width:1px,color:#ffffff
  class S agent
  class CI,A,K,C source
  class F workload
  class R,D,W,Web neutral
  style tel fill:#76839014,stroke:#768390,stroke-width:1px
  style trg fill:#76839014,stroke:#768390,stroke-width:1px
  style agt fill:#76839014,stroke:#768390,stroke-width:1px
```

Dotted lines are telemetry. Blue is the Ops Agent, teal the data, brown the sample workload, grey the trigger and
the output.

## Inputs

| Input | Default | Effect |
| --- | --- | --- |
| `enable_container_insights` | `false` | Add-on `amazon-cloudwatch-observability` v8.0.1-eksbuild.1 with Pod Identity, two log groups (3-day retention), the checkout-worker alarm. Apply after the `amazon-cloudwatch` NetworkPolicies are synced by Argo |
| `enable_ops_agent` | `false` | Agent Space and association (`awscc` provider), the read role, the web-app role, the shop-namespace access entry, the alarm rule |
| `ops_agent_api_destination_arn` | `""` | The API destination created below. Adds the rule target and its invoke role. The webhook URL and token are never inputs |
| `ops_agent_trigger_enabled` | `false` | The alarm rules are created `DISABLED`. Set `true` only after the access validation and the healthy alarm baseline, and only with `ops_agent_api_destination_arn` set (Terraform refuses otherwise) |
| `ops_agent_trigger_alarms` | `[]` | The one per-alarm rule the trigger enables: `["restart"]` or `["cpu"]`. An enabled trigger with no alarm or two alarms is refused |

Provider note: only `awscc` (pinned 1.112.0) provides the association and the Agent Space web-app configuration. Directed actions stay off (`elevated_actions_enabled = false`) and no elevated role exists.

## Permissions

* Agent role: `read-this-project` (`ops-agent-read-policy.json`). Every action is listed in AWS's `AIDevOpsAgentAccessPolicy`;
  `python3 -I check-ops-agent-policy.py` verifies it. Log reads are limited to the `/aws/containerinsights/<cluster>/application` group and the
  cluster's control-plane group. The cluster-wide performance group is not readable. Actions that accept no resource ARN keep `Resource: "*"`: `logs:DescribeLogGroups`,
  `logs:GetQueryResults`, `logs:StopQuery`, `logs:DescribeQueries`, the CloudWatch metric and alarm reads, `eks:ListClusters`
  and the `ec2:Describe*` calls. CloudTrail, IAM, X-Ray, S3, Secrets Manager and Bedrock are not granted.
* Kubernetes: Access Entry on the agent role, `AmazonAIOpsAssistantPolicy`, namespace scope `shop`. Namespace scope means
  no cluster-scoped reads (nodes). The namespace holds no Secret.
* Web-app role: AWS-managed `AIDevOpsOperatorAppAccessPolicy`, scoped to the Agent Space by a principal tag. It includes
  `secretsmanager:CreateSecret` and support-case actions, as AWS defines it.
* CloudWatch agent role: custom, `PutMetricData` limited to the `ContainerInsights` namespace and log writes limited to the two
  project groups. The managed `CloudWatchAgentServerPolicy` is the documented fallback.

## Add-on defaults (v8.0.1-eksbuild.1)

The configuration was checked against `aws eks describe-addon-configuration` (top-level `additionalProperties` is false) and the
rendered upstream chart. Only the capabilities this scenario needs are on.

| Capability (8.x default) | State here | Why |
| --- | --- | --- |
| Container Insights (legacy, enhanced) | on | Source of `pod_number_of_container_restarts`. It collects cluster-wide and cannot be narrowed to one namespace |
| Fluent Bit container logs | on, one input | Only `/var/log/containers/*_shop_*.log`. `dataplane-log.conf` and `host-log.conf` are empty and group creation is off |
| Application Signals and auto-instrumentation | off | No workload is instrumented. `monitorAllServices` is also set `false` |
| OTLP endpoint (hostPort 4317 and 4318, span metrics, profiles) | off | Unauthenticated plaintext receivers on every node. Not needed |
| OTEL Container Insights, kube-state-metrics, node-exporter | off | A second metric pipeline that would duplicate Container Insights |
| ServiceMonitor and PodMonitor scraping | off | Not used |
| DCGM and Neuron exporters | off | No accelerator nodes |

The operator Deployment and its pod-mutating webhook remain, because the add-on schema has no switch for them. All webhooks use
`failurePolicy: Ignore` and no annotation or auto-monitor rule selects a workload, so nothing is instrumented.

## Manual steps (console or CLI, in this order)

1. Deploy the platform as in the [operations guide](../docs/operations.md#deploy), steps 1 to 3.
2. Apply with `enable_container_insights=true`. Confirm the add-on is ACTIVE and the Container Insights log groups exist.
3. Healthy baseline: the `checkout-worker` StatefulSet that Argo CD syncs from `gitops/shop` is the baseline. Confirm that datapoints
   with value 0 exist for the alarm's dimensions (`get-metric-statistics`) and that the alarm is `OK` with data. No Pod is created by
   hand. `pod_number_of_container_restarts` is the restart count **per collection interval**, not a cumulative count (a crash-looping
   Pod reported 1 a minute while its restart count was 5), which is why the alarm threshold is 1 and it evaluates 10 periods.
4. Apply with `enable_ops_agent=true`. Note `ops_agent.agent_space_id`. The alarm rule exists but is `DISABLED`.
5. Console, Agent Space, Capabilities: create an **API key** webhook. The secret appears once and cannot be read again. Copy the
   endpoint URL. The CLI (`register-service --service eventChannel`, then `associate-service`) creates an **HMAC** webhook, which
   EventBridge cannot sign, so the console is required. Keep both values only in the terminal session, or in a mode-600 file
   outside every repository that is deleted right after step 6. Do not paste them into a ticket or a log.
6. Create the connection and API destination (the token goes to EventBridge, which stores it in its own Secrets Manager
   entry). Run the two `read` commands one at a time and paste the value each one waits for: the token, then the endpoint
   URL.

   ```sh
   read -rs TOKEN
   ```

   ```sh
   read -r WEBHOOK_URL
   ```

   ```sh
   CONNECTION_ARN=$(printf '{"ApiKeyAuthParameters":{"ApiKeyName":"Authorization","ApiKeyValue":"Bearer %s"}}' "$TOKEN" |
     aws events create-connection --name aws-agentic-sre-ops-agent --authorization-type API_KEY \
       --auth-parameters file:///dev/stdin --region eu-north-1 --query ConnectionArn --output text)
   unset TOKEN
   aws events create-api-destination --name aws-agentic-sre-ops-agent --http-method POST \
     --connection-arn "$CONNECTION_ARN" --invocation-endpoint "$WEBHOOK_URL" \
     --invocation-rate-limit-per-second 1 --region eu-north-1 --query ApiDestinationArn --output text
   unset WEBHOOK_URL
   ```

7. Set `ops_agent_api_destination_arn` to the ARN that the last command printed and apply. The rule stays `DISABLED`.
8. Enable a trigger only during an attended [deployment](../docs/operations.md), after the access checks and the alarm
   baseline: apply with `ops_agent_trigger_enabled=true` and `ops_agent_trigger_alarms=["restart"]` (restart faults) or
   `["cpu"]` (the cpu-saturation fault), and disable it again by a reviewed plan when the investigation has completed.
   Afterwards check the namespace boundary in the cluster audit log (`/aws/eks/<cluster>/cluster`, user name containing
   `ops-agent`): it must show successful reads in `shop` and only denials elsewhere.
9. Cause the incident with one [`scripts/incident.py`](../scripts/incident.py) transition on the workload branch: commit,
   verify, push and later `git revert`, as [`evaluation/shop.sh`](../evaluation/shop.sh) does for the evaluation cases.
   Wait for the alarm to return to `OK` without setting its state by hand.
10. Open the web application from the Agent Space console (IAM sign-in through the web-app role).

The webhook text and the alarm description state the symptom only (`Pod checkout-worker-0 in namespace shop ... restarted`).
EventBridge retries a failed delivery twice within 300 s with the same event, hence the same incident ID. Neither that
retry nor the service's deduplication of a repeated payload has been verified.

## Cleanup

0. Set `ops_agent_trigger_enabled=false` (or disable the rule) before anything else.
1. `aws devops-agent list-agent-spaces` and cancel any running investigation (`update-backlog-task --task-status CANCELED`,
   or the web app).
2. Revert any open incident commit. Apply with `ops_agent_api_destination_arn=""` so Terraform removes the rule target and invoke
   role first. Then delete the API destination and the connection (`aws events delete-api-destination`, `delete-connection`).
   Delete the webhook in the Agent Space console.
3. Disassociate the console-created `event_channel` association (`aws devops-agent disassociate-service`). Then apply the reviewed
   destroy plan. This removes the Agent Space, the roles, the
   access entry, the add-on, the alarm and the rule.
4. Delete the log groups the add-on created if any remain (`/aws/containerinsights/<cluster>/*`), confirm
   `aws devops-agent list-agent-spaces` returns none, and check Cost Explorer after 24 to 48 hours.

Nothing outside the project-named resources is changed. The account-level X-Ray destination is not touched by this feature.
