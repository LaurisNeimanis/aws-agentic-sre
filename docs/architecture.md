# Architecture

An upstream [HolmesGPT](https://holmesgpt.dev) server runs on Amazon EKS, answers questions about failing workloads and
reads the evidence it needs from Kubernetes and AWS. The repository provides the AWS foundation, the delivery pipeline,
the configuration and permissions of the investigator, and a sample workload to investigate.

## System

Two views of the same deployment. Solid lines are the investigation path, dotted lines delivery and telemetry. Blue is
the investigator, purple the model, teal the data sources and telemetry, brown the sample workload, grey people and
delivery.

### Investigation path

```mermaid
%%{init: {"look": "classic", "flowchart": {"rankSpacing": 40, "nodeSpacing": 30, "wrappingWidth": 400, "subGraphTitleMargin": {"top": 4, "bottom": 16}}}}%%
flowchart TB
  Op["Operator workstation<br/>kubectl, curl, runner"]
  API["EKS control plane<br/>Kubernetes API"]
  subgraph VPC["VPC"]
    H["HolmesGPT server, namespace ai-agent<br/>EKS worker, private subnet, eu-north-1"]
    EP["Bedrock Runtime<br/>private endpoint"]
  end
  BR["Amazon Bedrock<br/>Claude, EU profiles"]
  MCP["Hosted AWS MCP Server<br/>eu-central-1"]
  CW["CloudWatch and EKS APIs<br/>eu-north-1"]

  Op -->|"#nbsp;#nbsp;public endpoint,#nbsp;#nbsp;<br/>#nbsp;#nbsp;one operator /32#nbsp;#nbsp;"| API
  API -->|"#nbsp;#nbsp;port-forward:#nbsp;#nbsp;<br/>#nbsp;#nbsp;/api/chat, API key#nbsp;#nbsp;"| H
  H -->|"#nbsp;#nbsp;ServiceAccount:#nbsp;#nbsp;<br/>#nbsp;#nbsp;get, list, watch#nbsp;#nbsp;"| API
  H -->|"#nbsp;#nbsp;model calls#nbsp;#nbsp;"| EP --> BR
  H -->|"#nbsp;#nbsp;HTTPS through NAT,#nbsp;#nbsp;<br/>#nbsp;#nbsp;SigV4#nbsp;#nbsp;"| MCP
  MCP -->|"#nbsp;#nbsp;the role's calls#nbsp;#nbsp;"| CW
  classDef agent fill:#1f6feb,stroke:#0b4fa8,stroke-width:1px,color:#ffffff
  classDef model fill:#8250df,stroke:#5a2ea6,stroke-width:1px,color:#ffffff
  classDef source fill:#0f766e,stroke:#0a4f4a,stroke-width:1px,color:#ffffff
  classDef neutral fill:#5b6570,stroke:#3d444d,stroke-width:1px,color:#ffffff
  class H agent
  class EP,BR model
  class API,MCP,CW source
  class Op neutral
  style VPC fill:#76839014,stroke:#768390,stroke-width:1px
```

### Delivery and telemetry

```mermaid
%%{init: {"look": "classic", "flowchart": {"rankSpacing": 40, "nodeSpacing": 30, "wrappingWidth": 280, "subGraphTitleMargin": {"top": 4, "bottom": 16}}}}%%
flowchart TB
  Git["Git repository"]
  Charts["HolmesGPT<br/>Helm repository"]
  subgraph Node["EKS worker, private subnet"]
    Argo["Argo CD<br/>argocd"]
    Shop["Checkout and payments<br/>shop"]
    CI["Fluent Bit, CloudWatch agent<br/>amazon-cloudwatch"]
  end
  API["EKS control plane<br/>Kubernetes API"]
  CW["CloudWatch<br/>logs and metrics, eu-north-1"]

  Git -.->|"#nbsp;#nbsp;pulled by#nbsp;#nbsp;"| Argo
  Charts -.->|"#nbsp;#nbsp;pulled by#nbsp;#nbsp;"| Argo
  Argo -.->|"#nbsp;#nbsp;applies#nbsp;#nbsp;"| API
  Shop -.->|"#nbsp;#nbsp;logs, metrics#nbsp;#nbsp;"| CI
  CI -.->|"#nbsp;#nbsp;logs, metrics#nbsp;#nbsp;"| CW
  API -.->|"#nbsp;#nbsp;control-plane logs#nbsp;#nbsp;"| CW
  classDef neutral fill:#5b6570,stroke:#3d444d,stroke-width:1px,color:#ffffff
  classDef source fill:#0f766e,stroke:#0a4f4a,stroke-width:1px,color:#ffffff
  classDef workload fill:#9a6700,stroke:#6b4700,stroke-width:1px,color:#ffffff
  class Git,Charts,Argo neutral
  class API,CI,CW source
  class Shop workload
  style Node fill:#76839014,stroke:#768390,stroke-width:1px
```

The operator reaches the server only through the Kubernetes API. The public API endpoint exists while
`operator_public_cidr` is set; otherwise the API is private.

| Component | Role | Source |
| --- | --- | --- |
| AWS foundation | VPC, EKS 1.37, one ARM64 worker, Bedrock endpoint, IAM roles, telemetry and alarms | [Terraform](../terraform/README.md) |
| Delivery | Argo CD 3.6.7, one Application per part | [bootstrap](../gitops/cluster-bootstrap/README.md), [applications](../gitops/apps) |
| Investigator | HolmesGPT 0.50.0: upstream Helm chart pinned by version, image pinned by digest | [values](../gitops/holmes/values.yaml), [network policies](../gitops/holmes/manifests) |
| Model | Claude Haiku 5.5 by default; Sonnet 5.5 selectable per request when its profile is approved | [values](../gitops/holmes/values.yaml) |
| AWS access | Hosted AWS MCP Server, called with the investigator's IAM role | [role policy](../terraform/telemetry-read.tf) |
| Sample workload | A checkout worker and a payments service | [manifests](../gitops/shop), [fault helper](../scripts/incident.py) |
| Evaluation | Cases in HolmesGPT's eval format and a runner | [evaluation](../evaluation) |

The repository also contains optional, disabled-by-default resources for [AWS Ops Agent](../terraform/OPS-AGENT.md).
They are not part of the investigation path described here and are not validated with this release.

## Investigation flow

1. The operator sends a question with a symptom and a time to `/api/chat`, through a port-forward and with an API key.
2. HolmesGPT runs its agent loop. The model on Bedrock chooses tools from the Kubernetes, log, `bash`, internet and skill
   toolsets and from the AWS MCP tools, until it answers. `MAX_STEPS` is the configured limit on its steps.
3. Kubernetes reads use the Pod's ServiceAccount. AWS reads go to the hosted MCP server, signed with credentials from EKS
   Pod Identity.
4. The response carries the answer, every tool call with its result, and token and cost figures. The server keeps no
   conversation for follow-ups: the client sends the conversation history back. The server's log can retain earlier
   questions.

Telemetry reaches CloudWatch independently of the investigator: Container Insights metrics, application logs of the
sample workload's namespace and EKS control-plane logs.

## Design decisions

| Decision | Rationale |
| --- | --- |
| Run the upstream server and chart, configured through values | The agent loop, toolsets and API are maintained upstream |
| Limit access with RBAC and IAM | The limits hold whatever the model is asked or decides to do |
| Deliver through Argo CD, pinned to one commit | The running platform matches a reviewed revision; with automated sync on, manual changes are reverted |
| Let the sample workload follow its own branch | A fault or its recovery moves the workload without moving the rest of the platform |
| Call Bedrock through a private endpoint on EU inference profiles | Only approved models, only from this VPC |
| Use EKS Pod Identity | No OIDC provider, ServiceAccount annotation or stored AWS key |
| Use the hosted AWS MCP Server | Broad AWS read coverage without running a tool server in the cluster |
| Keep the emergency stop outside Terraform and GitOps | Neither a plan nor a sync can lift it by accident |

### Investigator configuration

The values file states only what differs from the chart's defaults:

| Setting | Value | Reason |
| --- | --- | --- |
| Model reasoning effort | `high` | Deeper investigation before answering |
| Context limit | 200,000 tokens | Bounds request size; Haiku 5.5 bills input above 100,000 tokens at five times the rate |
| `MAX_STEPS` | 40 | Configured limit on model calls per request; not exercised in server mode |
| API key | Existing Secret | A generated key would change on every Argo CD render |
| Usage telemetry | Off | No data sent to the chart's publisher |
| Prometheus and Robusta toolsets | Off | Neither is deployed |
| Pod security | `restricted` | Non-root, no privilege escalation, no capabilities |

## Cluster contract

Terraform creates these values and the manifests depend on them. [Tests](../tests/test_layout.py) check the network
addresses, identities and model list.

| Value | Used by |
| --- | --- |
| Region `eu-north-1` | Model list, MCP instructions, endpoint names |
| VPC `10.76.0.0/16`, control-plane subnets, service IP `172.20.0.1` | Egress rules of CoreDNS and the CloudWatch operator |
| Pod Identity for `ai-agent/holmes-holmes-service-account` (Helm release `holmes`) | Chart, IAM association |
| Approved EU inference profiles | IAM policy, model list |
| Repository URL | Manifests carry a placeholder that `scripts/bootstrap.py --repo` replaces |

Account ID, state bucket, operator principal and repository URL are deployment inputs and are not committed.

## Boundaries

Two identities matter: the investigator at runtime and Argo CD at deployment.

### Investigator

| Boundary | Enforced by |
| --- | --- |
| Cluster-wide `get`, `list` and `watch` on the chart's resource list; no writes, no Secrets | ClusterRole of the upstream chart |
| No change to AWS resources; log events only from the project's three log groups. One non-read action, `logs:StopQuery` | IAM role policy |
| Only approved EU model profiles, only through this VPC's endpoint | IAM and endpoint policy |
| Stop all model access | Operator-applied IAM deny ([emergency stop](operations.md#emergency-stop)) |
| Callers need the API key. In-cluster ingress is limited to Pods labelled as the Robusta runner or Holmes operator, in any namespace; neither is deployed | API key, the chart's and the repository's NetworkPolicies |

### Delivery

Argo CD is installed from the upstream manifest and holds cluster-wide permissions. Its AppProjects limit what each
Application may create:

| Application | May create |
| --- | --- |
| `holmes` | In `ai-agent`: ConfigMap, Service, ServiceAccount, Deployment, NetworkPolicy. Cluster-scoped: ClusterRole and ClusterRoleBinding |
| `shop` | In `shop`: ConfigMap, Service, StatefulSet, NetworkPolicy, Role, RoleBinding |
| `monitoring` | In `amazon-cloudwatch`: NetworkPolicy |
| `namespaces` | Namespaces |
| `root` | Applications and AppProjects in `argocd` |

These limits narrow mistakes; they are not a boundary against a hostile commit. The pinned revision defines the projects
themselves and can bind any cluster role, so it must be reviewed. The workload branch moves, and the check that it differs
from the release only by a known fault runs on the operator's side.

## Accepted residual risks

These are acceptable only because all data is synthetic. Review each one before using real data.

- **Open HTTPS egress.** A model steered by text in a log or object could send what it read to any host, through `bash`,
  the internet toolset or the AWS tool. The hosted AWS MCP Server publishes no fixed addresses to restrict egress to.
- **Cluster-wide read** of everything the chart's ClusterRole lists, including ConfigMaps and logs of platform
  namespaces. Secrets are excluded.
- **Generic AWS tool.** It can attempt any API, so the role policy is the only limit. Metric, alarm and listing reads have
  no resource scope, so other resources' names and figures are visible. `logs:StopQuery` is also unscoped.
- **Data leaves the workload Region.** AWS tool calls and results pass through the MCP server in `eu-central-1`.
- **Credentials in the Pod.** The server holds its permissions for as long as it runs, and its shell tool can read the
  Pod's tokens. Tool results are not masked for credential-shaped strings.
- **No spending cap.** There is no request guard or provider-side cap. `MAX_STEPS` has not been exercised in server mode.
- **Long-running server.** Its log can retain earlier questions.
- **Trusted Git.** Whoever controls the deployed revision controls the cluster; see [delivery](#delivery).
- **Limited change attribution.** The investigator cannot read Git history or earlier workload revisions. It can see which
  commit Argo CD synced, but not what the commit changed.

Image provenance and scan findings are in [THIRD-PARTY.md](../THIRD-PARTY.md).
