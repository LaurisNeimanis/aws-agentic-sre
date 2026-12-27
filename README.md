# Agentic SRE on AWS

AI-assisted incident diagnosis for workloads on Amazon EKS. Describe a symptom, and an AI investigator collects the
evidence, identifies the likely cause and proposes a fix for an engineer to review.

Built on [HolmesGPT](https://holmesgpt.dev) and Claude on Amazon Bedrock, deployed with Argo CD and Terraform. This is a
reference architecture and proof of concept, not a production-ready platform.

## Overview

When a service starts failing, the alert or ticket usually describes only the symptom. The cause may be in logs,
configuration, network rules or cloud telemetry, and finding it means checking each in turn. This solution automates that
first pass.

- **Investigates from a plain-language question**, choosing which data to read as it goes.
- **Reads Kubernetes and AWS**: objects, events and logs from the cluster; CloudWatch logs, metrics and alarms, and EKS
  cluster details from AWS.
- **Shows its work**: each answer comes with the tool calls and results behind it.
- **Leaves changes to engineers**: the investigator cannot change cluster or AWS resources. Its one non-read AWS action
  cancels a running log query.
- **Ships with a test bed**: a small sample application, repeatable faults and evaluation cases.

## Why a Dedicated Investigator

General-purpose coding agents such as [Claude Code](https://code.claude.com/docs/en/overview) and
[Codex](https://learn.chatgpt.com/docs) can investigate an incident too: both connect to tools through MCP
([Claude Code](https://code.claude.com/docs/en/mcp), [Codex](https://learn.chatgpt.com/codex/extend/mcp)), run
non-interactively ([Claude Code](https://code.claude.com/docs/en/headless),
[Codex](https://learn.chatgpt.com/codex/non-interactive-mode)) and have configurable permissions. In an engineer's
terminal, what they can reach depends on that engineer's credentials and setup. This repository does the setup once, for
a service with its own identity and narrow access.

| Property | In this project |
| --- | --- |
| Preconfigured access | The deployment gives the investigator its Kubernetes and AWS identities; it uses no one's personal credentials |
| Scoped permissions | No Secret reads or workload writes in Kubernetes; no change to AWS resources ([one non-read action](docs/architecture.md#boundaries)) |
| Integrated tools | Kubernetes, log and AWS tools configured together; AWS reads are recorded in CloudTrail under the investigator's role |
| Reusable API | `/api/chat`, used by the operator and the evaluation runner |
| Repeatable evaluation | Thirteen cases to compare a model or configuration change |
| Human-controlled remediation | No write access; a fix reaches the cluster as a reviewed Git change |

These are design properties: the project has not compared the investigator with a general-purpose agent, or measured time
to resolution or engineer time saved. A person starts every investigation; triggering one from a CloudWatch alarm is
[planned](docs/roadmap.md#v020), not built.

## Architecture

```mermaid
%%{init: {"look": "classic", "flowchart": {"rankSpacing": 42, "nodeSpacing": 30, "wrappingWidth": 280, "subGraphTitleMargin": {"top": 4, "bottom": 16}}}}%%
flowchart TB
  subgraph inv["Investigation, on demand"]
    E["Engineer"] -->|"#nbsp;#nbsp;symptom#nbsp;#nbsp;"| H["HolmesGPT investigator<br/>on Amazon EKS"]
    H <-->|"#nbsp;#nbsp;model calls#nbsp;#nbsp;"| BR["Claude on<br/>Amazon Bedrock"]
    H -->|"#nbsp;#nbsp;reads#nbsp;#nbsp;"| K["Kubernetes API<br/>objects, events, logs"]
    H -->|"#nbsp;#nbsp;reads#nbsp;#nbsp;"| A["CloudWatch and EKS<br/>via AWS MCP Server"]
    BR --> R
    K --> R["Cause, evidence<br/>and proposed fix"]
    A --> R
  end
  subgraph del["GitOps delivery"]
    Git["Git repository"] -.->|"#nbsp;#nbsp;pulled by#nbsp;#nbsp;"| Argo["Argo CD<br/>on Amazon EKS"]
    Argo -.->|"#nbsp;#nbsp;applies#nbsp;#nbsp;"| P["Investigator and<br/>sample workload"]
  end
  R -.->|"#nbsp;#nbsp;engineer reviews#nbsp;#nbsp;<br/>#nbsp;#nbsp;and commits the fix#nbsp;#nbsp;"| del
  classDef agent fill:#1f6feb,stroke:#0b4fa8,stroke-width:1px,color:#ffffff
  classDef model fill:#8250df,stroke:#5a2ea6,stroke-width:1px,color:#ffffff
  classDef source fill:#0f766e,stroke:#0a4f4a,stroke-width:1px,color:#ffffff
  classDef neutral fill:#5b6570,stroke:#3d444d,stroke-width:1px,color:#ffffff
  class H,R agent
  class BR model
  class K,A source
  class E,Git,Argo,P neutral
  style inv fill:#76839014,stroke:#768390,stroke-width:1px
  style del fill:#76839014,stroke:#768390,stroke-width:1px
```

Solid lines are an investigation; dotted lines are delivery through Git. Blue is the investigator and its answer,
purple the model, teal the data it reads, grey people and delivery.
The [architecture document](docs/architecture.md) shows the network paths, identities and boundaries.

| Design choice | Benefit |
| --- | --- |
| Upstream HolmesGPT server and Helm chart | The investigation engine is maintained upstream; this repository holds its configuration and infrastructure |
| Scoped access through Kubernetes RBAC and AWS IAM | Permissions, not prompts, limit what the investigator can do |
| GitOps delivery with Argo CD | Platform and application changes are versioned, reviewable and reversible |
| Private Bedrock endpoint and EU inference profiles | Model access is limited to approved models through the project's network |
| EKS Pod Identity | No long-lived AWS keys to store or rotate |
| Emergency stop based on IAM | Model access can be cut off without relying on the cluster |

## How It Works

1. **Ask.** An operator sends the symptom and the time it started to the HolmesGPT API.
2. **Investigate.** The model reads cluster state, logs and, where useful, AWS telemetry until it can explain the symptom.
3. **Review.** The engineer receives the cause, the supporting evidence and a proposed fix.
4. **Fix.** The engineer verifies the finding and applies the change through Git.

## Example Investigation

The sample application is a small shop. A **checkout worker** processes batches and, before each one, checks that the
**payments service** is reachable. Network rules block all traffic unless it is explicitly allowed. For this test, the
rule that lets the worker reach the payments service was deliberately broken.

### Symptom

> The checkout worker in the shop namespace has been restarting repeatedly since around 10:04 UTC on 2026-12-24. Why, and
> what should we change to fix it?

### Evidence

| What the investigator found | What it shows |
| --- | --- |
| Worker log: `dependency payments-api unreachable`, `timed out`, three times, then exit code 1 | The worker stops because it cannot reach the payments service, not because it runs out of memory |
| Payments service running and ready, with no restarts | The service itself is healthy |
| The worker is allowed to send requests to the payments service | The outgoing side is not the problem |
| The payments service accepts requests only from applications labelled `checkout-client` | The incoming side admits the wrong caller: the worker is labelled `checkout-worker` |

### Root cause

A network rule (`payments-ingress-from-worker`) names the wrong caller. The worker's requests are silently dropped, its
check times out, and Kubernetes keeps restarting it.

### Recommended remediation

Correct the rule in Git. A manual change to the cluster would be reverted by Argo CD.

```diff
 # NetworkPolicy payments-ingress-from-worker
-app: checkout-client
+app: checkout-worker
```

Then confirm that the worker is ready and no longer restarting.

The investigation took 33 seconds. It could not retrieve logs from the first failures or test the connection from inside
the worker, and said so.
[Full answer](docs/evidence/v1/final-1/03_restart_dependency_policy.md).

## Results

Ten injected faults and three control cases, run twice on EKS with Claude Haiku 5.5 on 2026-12-24, on a development
revision ([validation coverage](docs/evaluation.md#validation-coverage)). Each question described a symptom, never the
cause.

| Measure | Run 1 | Run 2 |
| --- | --- | --- |
| Correct root cause, supported by collected evidence | 10 of 10 | 10 of 10 |
| Complete answer, including the expected fix | 8 of 10 | 8 of 10 |
| Control cases meeting every expected item | 2 of 3 | 3 of 3 |
| Answers with no material false statement found | 10 of 13 | 8 of 13 |

A request took 10 to 90 seconds and cost about USD 0.005 to 0.015 in model usage at list price.

When reading these results:

- **Check claims about history.** Statements about when something changed, or what does not exist, were not reliable.
- **Scope is small.** The sample application has two Pods, each case ran twice, and grading was done by AI assistants,
  without independent human review.
- **AWS evidence is not yet proven to help.** Every fault was diagnosed from Kubernetes data alone. AWS access was
  verified separately.

See the [evaluation report](docs/evaluation.md) for the method, findings and answers.

## Getting Started

> **Use synthetic data only.** The investigator can read across the whole cluster and send data over HTTPS to any
> address, and AWS queries pass through a server in another Region. Review the
> [accepted risks](docs/architecture.md#accepted-residual-risks) before adapting the deployment.

### Deploy in your own account

**Requirements**

- An AWS account with access to Claude models in Amazon Bedrock in `eu-north-1`.
- Your own copy of this repository (SHA-1 object format) that Argo CD can read.
- Terraform, AWS CLI, Kubernetes tools and Python; the
  [operations guide](docs/operations.md#prerequisites) lists the versions.

Infrastructure costs an estimated USD 0.36 an hour, plus model and telemetry charges.

Use an isolated sandbox account. The [operations guide](docs/operations.md) is the runbook, with every command, check and
expected result.

1. [Provision](docs/operations.md#1-aws-foundation) the AWS foundation with Terraform.
2. [Bootstrap](docs/operations.md#2-cluster-bootstrap) Argo CD and enable strict network policy.
3. [Register](docs/operations.md#3-register-the-platform) the applications, create the API key and sync.
4. [Enable](docs/operations.md#4-telemetry-and-model-access) telemetry and model access, then
   [check](docs/operations.md#5-check-before-the-first-model-call) before the first model call.
5. [Investigate](docs/operations.md#investigating) or [evaluate](docs/operations.md#evaluating), then
   [tear down](docs/operations.md#teardown).

## Documentation

- [Architecture](docs/architecture.md): components, security boundaries and risks
- [Evaluation](docs/evaluation.md): test cases, results and limits
- [Operations](docs/operations.md): deploying, investigating, evaluating, stopping and tearing down
- [Release notes](docs/release.md): release scope, validation and known limitations
- [Roadmap](docs/roadmap.md): planned work, including alert-triggered investigation and Git change correlation

## Ownership and AI assistance

I defined the project objectives, engineering constraints, validation strategy and release criteria, and made the final
architectural decisions. AI agents assisted with research, task specification, architecture proposals, implementation,
testing and documentation under my direction. AI agents also executed the evaluation and graded its answers, without
independent human review.

## License

[Apache-2.0](LICENSE). Third-party components keep their own licenses; see [THIRD-PARTY.md](THIRD-PARTY.md) and
[NOTICE](NOTICE). This is an independent project, not sponsored or endorsed by AWS, Anthropic or the HolmesGPT project.
