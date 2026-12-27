# Argo CD bootstrap

This directory installs one Argo CD 3.6.7 controller on the private EKS cluster. The Kustomize source points at the upstream release
commit and pins every rendered image by digest. Render it with `kubectl kustomize gitops/cluster-bootstrap`.

The order of operations and the commands are in the
[operations guide](../../docs/operations.md#2-cluster-bootstrap). `coredns-policy.yaml` admits CoreDNS before VPC CNI
strict mode starts. A private repository's read-only token is held only as an Argo CD repository Secret; no credential is
in Git.

What differs from the upstream install:

- Dex, the ApplicationSet controller and the notifications controller are removed: no SSO, no ApplicationSet and no notification channel
  exist, and these controllers hold Secret access. The ApplicationSet CRD stays because the API server lists it. `argocd-server` stays,
  for the private UI through port forwarding.
- Resources are tracked by annotation, so the Helm release selector labels stay intact.
- `timeout.reconciliation` is 60 s, so that a Git change and its revert reach the shop quickly.
- The `default` project permits no source, no destination and no namespaced resource, so an Application must name a project that does.
- A NetworkPolicy keeps Argo CD traffic to its own Pods, DNS, the Kubernetes API and HTTPS Git sources. No project workload inherits it.

No ingress is created and no ExternalDNS is used. Reachability is a private port forward. On a cluster that already runs Argo CD, qualify that
installation and register the platform on the existing controller instead.
