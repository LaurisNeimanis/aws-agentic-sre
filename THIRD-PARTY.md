# Third-party software

This project deploys the software below and does not redistribute it. Each component keeps its own licence. The project's
own code and configuration are Apache-2.0 ([LICENSE](LICENSE)). The data of this reference deployment are synthetic only.

## Version policy

Prefer the latest stable, mutually compatible releases that are at least seven days old when a change is made. The age is
a flexible default: a newer release is adopted with a short written justification. Images are pinned by tag and digest,
Terraform providers and modules by version and lock file, CI actions by commit. A validated version is not replaced
automatically.

## Images and chart

Vulnerability counts are Trivy 0.77.0, `linux/arm64`, HIGH and CRITICAL only, on the date shown. A count says that an
affected package version is present, not that its code runs.

| Component | Pin | Licence | Provenance evidence | HIGH / CRITICAL |
| --- | --- | --- | --- | --- |
| HolmesGPT 0.50.0 | `docker.io/robustadev/holmes:0.50.0@sha256:4003351d21897f36d0b30b68a69574683f944246e018415bf90a600992de5a9a` | Apache-2.0 | digest; BuildKit attestation without source binding; no signature | 22 / 2 (2026-12-23); both CRITICAL entries are CVE-2026-37236 in `grpc-gateway` inside the bundled `argocd` binary |
| HolmesGPT Helm chart 0.50.0 | archive SHA-256 `287dccfd001a095e49f71f34c77b6fe6540e010122790182bcea76e6d2602c3a` (checked in CI) | Apache-2.0 | Argo CD does not verify the digest | — |
| Argo CD v3.6.7 | `quay.io/argoproj/argocd:v3.6.7@sha256:a7a33ec4006a976e962585ba7333777e5c065ba92e7860b4d5f8a91f6e826910` | Apache-2.0 | cosign keyless signature verified 2026-12-24, issued to the release workflow at commit `803c55c` | 34 / 1 (2026-12-24) |
| Redis 8.10.3 (Argo CD cache) | `docker.io/library/redis:8.10.3-alpine@sha256:7958cfbb9d152f87dadfbc89f1b0b15938f0b81ff8982feb327476f4911935c3` | RSALv2, SSPLv1 or AGPLv3 | Docker Official Image, BuildKit provenance; unsigned | 7 / 0 (2026-12-13) |
| Python 3.15.2 (synthetic shop) | `docker.io/library/python:3.15.2-alpine3.24@sha256:0f9552bb28711333da16915ec146f5e6bb44a7fdac9ced15dc17c2e0206346dd` | PSF | Docker Official Image, BuildKit provenance; unsigned | 15 / 0 (2026-12-13) |

The add-on `amazon-cloudwatch-observability` `v8.0.1-eksbuild.1` runs AWS-published images; their public equivalents
were scanned on 2026-12-13: aws-for-fluent-bit 3.5.9 (16 / 0), cloudwatch-agent 1.300075.0b2061 (4 / 0),
cloudwatch-agent-operator 3.9.0 (1 / 0). The EKS-managed system add-ons (VPC CNI, kube-proxy, CoreDNS, Pod Identity
Agent) and the worker AMI's packages are **not scanned**.

The hosted AWS MCP Server (`aws-mcp.eu-central-1.api.aws`) is an AWS-operated service under the AWS service terms. It is
not versioned or pinned: AWS changes it.

### Disposition

The CRITICAL entries are accepted by class for this synthetic-data PoC: the bundled `argocd` binary belongs to a tool the
investigator does not enable. Argo CD's own image has the same CRITICAL entry,
CVE-2026-37236 in `grpc-gateway` 1.16.0, with no fixed 1.x release: a header can change the HTTP method behind a proxy that filters
by method. No such proxy exists here; the API server is reached by port-forward only. This is not a CVE-by-CVE reachability analysis. The HIGH findings are in base packages and
bundled libraries that only the publishers can rebuild. The investigator's server is long-running, has `bash` and
internet toolsets and HTTPS egress to any address, so read the
[accepted residual risks](docs/architecture.md#accepted-residual-risks).

## Advisory check

GitHub security advisories of the upstream repositories and latest releases, checked on 2026-12-24 and again on
2026-12-26.

| Component | Latest release on 2026-12-24 | Advisories and assessment |
| --- | --- | --- |
| HolmesGPT 0.50.0 | 0.50.0 (2026-12-19) | the one critical server advisory (GHSA-6m4w-cmhp-f95f) is fixed in 0.34.0 |
| LiteLLM 1.103.10 (inside the image) | not assessed | critical and high advisories of 2026-12-18 and 2026-12-23 concern the **LiteLLM Proxy**; this deployment uses the SDK and runs no proxy |
| Argo CD 3.6.7 | 3.6.7 (2026-12-15) | fixes four advisories published on 2026-12-15: GHSA-32j2-vqvw-hj3m and GHSA-43vj-mr2c-f2gw (critical), GHSA-88wr-8qw5-5gwv and GHSA-fjhc-m6c2-3224 (high). Do not downgrade to 3.6.6 |
| Terraform 1.17.3, providers `aws` 6.75.0 and `awscc` 1.112.0, `vpc` module 6.9.0 | same | none new |
| `eks` module 21.30.2 | 21.31.0 (2026-12-22) | Karpenter permissions only; not used here |
| Trivy 0.77.0, TFLint 0.66.0, CI actions | same | Trivy advisories are fixed at or below 0.72.0 |
| EKS add-ons and AMI `1.37.4-20261220` | pins equal the AWS defaults and recommended AMI | newer non-default add-on builds exist |

The recheck on 2026-12-26 found no advisory published since 2026-12-20 for the other components, Redis, yq or the MCP
SDK. Newer releases found then (the `eks` module, yq, Redis, Python and non-default add-on builds) were not adopted.
Images were not rescanned.

## Tools used by the checks (not redistributed)

| Tool | Version | Licence |
| --- | --- | --- |
| Terraform CLI | 1.17.3 | Business Source License 1.1, used as a tool only |
| Providers `aws` 6.75.0, `awscc` 1.112.0 | locked | MPL-2.0 |
| Modules `terraform-aws-modules/eks` 21.30.2, `vpc` 6.9.0 | pinned | Apache-2.0 |
| TFLint 0.66.0, ruleset `aws` 0.50.0 | pinned in CI | MPL-2.0 |
| Trivy 0.77.0 | pinned by digest in CI | Apache-2.0 |
| kubectl (Kustomize), Helm, yq 4, Python 3.13 | runner image | Apache-2.0, MIT, PSF |
| LiteLLM SDK, MCP SDK (inside the HolmesGPT image) | as shipped | MIT (LiteLLM's `enterprise/` directory is separately licensed and unused) |
