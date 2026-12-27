# Release notes

## v0.1.0

On-demand, read-only incident diagnosis for Kubernetes workloads on Amazon EKS. A reference architecture and proof of
concept, not a production-ready platform.

### Included

| Area | Content |
| --- | --- |
| Foundation | Terraform for EKS 1.37, one ARM64 worker, a private Bedrock endpoint, Pod Identity, Container Insights and alarms |
| Delivery | Argo CD 3.6.7, one Application per part |
| Investigator | HolmesGPT 0.50.0, upstream chart and image, read-only Kubernetes access |
| AWS integration | Hosted AWS MCP Server with a [read-scoped role](architecture.md#boundaries) |
| Test bed | Sample workload, fault injection through Git, ten fault cases, three controls and a runner |
| Optional | AWS Ops Agent resources, off by default and not validated with this release |

### Validation

The release's runtime files were deployed to AWS from a clean clone on 2026-12-26: four evaluation cases, AWS telemetry
reads, the emergency stop and teardown. The published [evaluation results](evaluation.md#results-2026-12-24) come from the
full series of 2026-12-24, run on an earlier development revision. See
[validation coverage](evaluation.md#validation-coverage) for what each deployment exercised.

### Known limitations

- Answers were graded by AI assistants, without independent human review.
- The full evaluation series was not repeated on the released code.
- No fault case needed AWS evidence, so a diagnostic benefit of AWS access is not yet shown.
- The `MAX_STEPS` limit has not been exercised in server mode.
- The reported costs are list prices and estimates, not billed amounts.
- The deployment is for synthetic data only; see the [residual risks](architecture.md#accepted-residual-risks).

Planned work, including alert-triggered investigation, is in the [roadmap](roadmap.md).
