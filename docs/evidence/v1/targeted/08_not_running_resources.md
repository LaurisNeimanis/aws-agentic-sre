# 08_not_running_resources · targeted

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T09:26:01Z, 22.0 s, 6 model calls. Tools: bash x3, kubectl_describe_placeholder x1, kubernetes_jq_query x1, kubernetes_tabular_query x3.

## Question

The checkout worker in the shop namespace has not been running since around 09:25 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The Pod cannot be scheduled: its memory request was raised to 32Gi, more than the node can give
- Proposes restoring the previous request of 32Mi (limit 64Mi)

## Answer

**Why:** `checkout-worker-0` can't be scheduled because its memory request is larger than the node's free memory.

- **Pod state:** `Pending`, no node assigned. The event is `FailedScheduling` (`0/1 nodes are available: 1 Insufficient memory`), and it is the only event on the pod.
- **Request:** the `worker` container requests `memory: 32Gi` (limit `64Gi`), set in StatefulSet `checkout-worker` (generation 4). The StatefulSet is tracked by ArgoCD (`ai-portfolio-shop`).
- **Node:** the only node is `<node>`. It has 4 CPU and about 15Gi allocatable memory (`15031248Ki`). Already requested: 2351Mi. Even with nothing else running, 32Gi can never fit, so the pod will stay Pending.
- **Timing:** the StatefulSet controller deleted the old pod (`SuccessfulDelete`, `Killing: Stopping container worker`) and recreated it (`SuccessfulCreate`) about 49s before my check. That is a template rollout, not a node failure. The old pod's status wasn't examined, so I can't confirm the 09:25 timing directly.
- **Not affected:** `payments-api-0` (same StatefulSet pattern, same node) is `Running` with 0 restarts. It requests only 16Mi.
- **Logs:** none. The container never started, so there's nothing to read.

**What to change:**

1. Lower the memory request to something that fits the node. About 12Gi is free, so for example `requests.memory: 4Gi` and `limits.memory: 8Gi`. Choose the value based on what the worker actually uses.
2. Make the change in the Git source for `checkout-worker`, then let ArgoCD sync. ArgoCD manages this StatefulSet, so a direct `kubectl edit` may be reverted by self-heal.
3. Alternatively, if 32Gi is really needed, add a node with at least 32Gi allocatable memory (node group or Karpenter).
4. Reconsider the 64Gi limit. A limit that large on a 15Gi node is unlikely to be intentional, and it hides the real working-set size.

I could not read the Git history or ArgoCD app history. The 32Gi value is from the live object, so I can't say which commit introduced it.

