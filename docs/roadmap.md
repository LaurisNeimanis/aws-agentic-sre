# Roadmap

The next feature release, `v0.2.0`, aims to move from on-demand diagnosis to findings an engineer can act on directly.
None of the work below is part of [v0.1.0](release.md). Each item builds first on what HolmesGPT, AWS or
existing monitoring already provides.

## v0.2.0

In priority order:

| # | Capability | Purpose | Done when |
| ---: | --- | --- | --- |
| 1 | **AWS-specific incidents** | Test faults whose deciding evidence exists only in AWS: CloudWatch, control-plane logs, IAM or a managed dependency | Each case is missed without the AWS tools and solved with them |
| 2 | **Git change correlation** | Read-only Git and Argo CD access, and previous workload values, so findings name what changed | The finding cites the commit that introduced the fault |
| 3 | **Alert-triggered investigation** | Have a finding ready when an engineer picks up a CloudWatch alarm, with deduplication, cooldown and a cost limit. HolmesGPT has no CloudWatch receiver, so the trigger needs design | One fault produces one unattended investigation within the limit |
| 4 | **Engineer-ready findings** | Deliver cause, evidence, a Git-based fix and stated uncertainty where engineers work | A reviewer can act without repeating the reads |
| 5 | **Measured time savings** | Compare time to a verified cause with and without the finding, against a human baseline | Results reported with their sample size |
| 6 | **AWS Ops Agent comparison** | Run the same faults and evidence classes against both investigators, with a rubric fixed in advance | Results per criterion, without declaring a winner, published with the information needed to replicate them |

Items 1 and 2 come first, because the comparison and the time measurement depend on them.

## Before use with real data

Narrower egress, masking of credentials in tool results, a provider-side spending cap and a review of each
[residual risk](architecture.md#accepted-residual-risks).

## Possible later work

Scheduled risk reviews, engineering assistance using the same governed tools and a wider incident catalogue. Automatic
remediation, an AI gateway, high availability and multi-tenancy are out of scope.
