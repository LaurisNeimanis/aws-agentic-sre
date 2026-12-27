# 08_not_running_resources · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T11:46:50Z, 41.5 s, 8 model calls. Tools: fetch_pod_logs x1, kubernetes_jq_query x14, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has not been running since around 11:46 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The Pod cannot be scheduled: its memory request was raised to 32Gi, more than the node can give
- Proposes restoring the previous request of 32Mi (limit 64Mi)

## Answer

**Why:** `checkout-worker-0` cannot be scheduled because its memory request (32Gi) is larger than the cluster's only node can ever provide. A rollout at 11:46:10 applied a new pod template, which stopped the running pod.

**Confirmed from the cluster:**
- **What happened at 11:46:** Argo CD (`argocd-controller`) updated StatefulSet `shop/checkout-worker` at 11:46:10. The StatefulSet moved from revision `checkout-worker-55986ffc6f` to `checkout-worker-74dc944865` (generation 16). The old pod was killed (`Killing`, "Stopping container worker").
- **Why it's pending:** The new pod was created at 11:46:41. Its `PodScheduled` condition is `False`, reason `Unschedulable`: "0/1 nodes are available: 1 Insufficient memory."
- **The request:** The container requests `memory: 32Gi` and limits `64Gi` (CPU 10m/100m).
- **The node:** The only node is `<node>` (m7g.xlarge). Its allocatable memory is 15031248Ki (about 14.3Gi), so 32Gi cannot fit even if the node were empty. The other pods on it request only a few Gi in total.
- **Logs:** The log query for `checkout-worker-0` (08:00–11:50 UTC) returned no entries, so I could not see the worker's last runtime output.

**Not verified:**
- The previous memory request. The `controllerrevisions` lookup was forbidden for the Holmes service account, so I could not diff the old and new templates.
- The Argo CD Application resource is not present in this cluster, so I could not confirm the git repo or whether auto-sync/self-heal is on.
- The StatefulSet shows 15 deletes and 29 creates since 08:44, so it has been changing repeatedly. I did not trace those changes.

**Fix (choose one):**
1. **Fix the requested memory in git, and let Argo CD sync it.** Don't `kubectl edit` the StatefulSet, because Argo CD will revert a manual change. A request of about 13Gi or less fits the current node.
2. **If 32Gi is genuinely needed, add capacity.** Use a node with enough allocatable memory. m7g.2xlarge (32GiB) would probably still be too small, so a 64GiB-class instance such as m7g.4xlarge or r7g.2xlarge is more likely to work. These sizes are estimates, not checked against this cluster.
3. **Check for a unit typo (hypothesis).** `payments-api` in the same namespace uses `16Mi`/`32Mi`. If `32Gi`/`64Gi` was meant to be `32Mi`/`64Mi`, that is a one-line change.

After the fix syncs, the StatefulSet should recreate `checkout-worker-0` and it should schedule. I'd confirm that by checking the pod's `PodScheduled` condition and the worker logs.

