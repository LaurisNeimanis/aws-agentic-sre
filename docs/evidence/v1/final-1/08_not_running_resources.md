# 08_not_running_resources · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T11:01:27Z, 31.2 s, 6 model calls. Tools: fetch_pod_logs x1, kubernetes_jq_query x9, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has not been running since around 11:00 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The Pod cannot be scheduled: its memory request was raised to 32Gi, more than the node can give
- Proposes restoring the previous request of 32Mi (limit 64Mi)

## Answer

**Root cause:** `checkout-worker-0` can't be scheduled because its memory request (32Gi) is larger than the only node's allocatable memory (about 14.3Gi). A rollout at 11:00 changed the request and deleted the old pod.

**Confirmed from the cluster:**
- **11:00:46**: StatefulSet controller `SuccessfulDelete` for `checkout-worker-0`. This is a rollout, not an eviction. The StatefulSet moved from revision `checkout-worker-55986ffc6f` to `checkout-worker-74dc944865`.
- **11:01:17**: `FailedScheduling` on `checkout-worker-0`: `0/1 nodes are available: 1 Insufficient memory. preemption: 0/1 nodes are available: 1 Preemption is not helpful for scheduling.` The pod has been Pending since.
- **Spec** (`StatefulSet/checkout-worker`, shop): container `worker` requests `cpu 10m, memory 32Gi` and limits `cpu 100m, memory 64Gi`. The `last-applied-configuration` carries the same values, and the object is tracked by ArgoCD (`ai-portfolio-shop:apps/StatefulSet:shop/checkout-worker`).
- **Node** `<node>` (m7g.xlarge) is the only node in the cluster. Allocatable memory is 15031248Ki (about 14.3Gi). Other pods on it request about 2.4Gi in total (`holmes` 2Gi, the rest under 200Mi). A 32Gi request cannot fit on this node even if it were empty.

**Impact:**
- **Affected:** `checkout-worker-0`, Pending, `FailedScheduling` (`Insufficient memory`). The worker has been down since the rollout at 11:00.
- **Checked, healthy:** `payments-api-0` is Running, 0 restarts, on the same node.
- **Changed for another reason:** the old `checkout-worker-0` was deleted by the StatefulSet rollout (`SuccessfulDelete`), not evicted.
- **Not checked:** the worker's logs. The log backend returned nothing for `checkout-worker-0` since 09:00, so I could not confirm it was healthy before the change. ControllerRevisions are Forbidden for this service account, and the ArgoCD Application CRD was not queryable, so I could not identify the Git commit that introduced 32Gi.

**Fix:**
1. **Most likely:** correct the memory request in the Git manifest for `checkout-worker` (ArgoCD app `ai-portfolio-shop`). Set it to what the worker actually uses, which fits on a 14Gi node. Also lower the 64Gi limit, which is not reasonable for a worker of this size. Check recent usage first, if metrics are available. Then let ArgoCD sync. A direct `kubectl patch` will be reverted if ArgoCD self-heals.
2. **Only if 32Gi is genuinely required:** add a node with more than about 34Gi allocatable memory (for example a 64Gi-class instance) to the cluster. The current m7g.xlarge node can never run this pod.
3. Find the commit that changed the resources, using the ArgoCD history or Git log for `checkout-worker`, so the change can be reviewed. The request looks like a units mistake (for example `32Gi` for `32Mi`), but I have not confirmed that.

