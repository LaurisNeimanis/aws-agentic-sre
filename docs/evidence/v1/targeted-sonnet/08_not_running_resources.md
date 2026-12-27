# 08_not_running_resources · targeted-sonnet

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-sonnet-5-5, started 2026-12-24T09:38:40Z, 16.6 s, 4 model calls. Tools: bash x3, kubernetes_tabular_query x1.

## Question

The checkout worker in the shop namespace has not been running since around 09:37 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The Pod cannot be scheduled: its memory request was raised to 32Gi, more than the node can give
- Proposes restoring the previous request of 32Mi (limit 64Mi)

## Answer

**Cause:** `checkout-worker-0` is stuck `Pending` because the scheduler can't place it. Its memory request is far larger than the node can supply.

**Evidence**
- Scheduler event on `Pod/checkout-worker-0`: `FailedScheduling: 0/1 nodes are available: 1 Insufficient memory. preemption: 0/1 nodes are available: 1 Preemption is not helpful for scheduling.`
- The `checkout-worker` StatefulSet (container `worker`) asks for:
  - **requests:** `cpu: 10m`, `memory: 32Gi`
  - **limits:** `cpu: 100m`, `memory: 64Gi`
- The cluster has one node, `<node>`, with about 14.3 GiB allocatable memory (15031248Ki). Only about 2.3 GiB of that is requested now, so the node is mostly free. A 32Gi request can never fit on it, and preemption can't help.
- The StatefulSet is at generation 6 and `updateRevision` (`74dc944865`) differs from `currentRevision` (`55986ffc6f`). The events show the pod was deleted and recreated several times (`SuccessfulDelete` ×5 over 18m), which fits repeated edits to the spec. I couldn't read the controller revisions (RBAC forbids listing `controllerrevisions`), so I can't see what the earlier values were.
- The StatefulSet is tracked by Argo CD (`ai-portfolio-shop`), so the 32Gi/64Gi values were most likely committed to the Git source and synced from there.
- `payments-api-0` is `Running` and healthy. Its requests are only 16Mi.

**Fix**
1. In the Git manifest for `checkout-worker`, which Argo CD syncs, set realistic memory values. These are example numbers, since I couldn't see the earlier values or the actual usage. Check them against real usage first.
   ```yaml
   resources:
     requests: {cpu: 10m, memory: 256Mi}   # example
     limits:   {cpu: 100m, memory: 512Mi}  # example
   ```
   The values were probably meant to be Mi, not Gi.
2. Sync in Argo CD. Don't hand-edit the live object, because Argo will revert it. The StatefulSet will then roll the pod and the scheduler can place it.
3. If the worker really needs 32Gi or more, add a node with enough memory. The current node is about 14 GiB.

**Not verified:** I didn't check worker logs because the pod never started. I couldn't confirm the exact time of the bad change or who made it. Check the Argo CD or Git history for `checkout-worker` around 09:20–09:37 UTC.

