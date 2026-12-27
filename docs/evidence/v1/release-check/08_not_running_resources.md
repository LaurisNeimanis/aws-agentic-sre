# 08_not_running_resources · release-check

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T15:41:01Z, 29.9 s, 6 model calls. Tools: fetch_pod_logs x1, kubernetes_jq_query x10, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has not been running since around 15:40 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The Pod cannot be scheduled: its memory request was raised to 32Gi, more than the node can give
- Proposes restoring the previous request of 32Mi (limit 64Mi)

## Answer

**Root cause: `checkout-worker-0` is Pending because its memory request (32Gi) is larger than the only node in the cluster can allocate.**

**Timeline (UTC, 2026-12-24)**
- 15:16:45: ConfigMap `checkout-config` created. No other worker changes appear in the events.
- 15:40:21: ArgoCD (`argocd-controller`) updated StatefulSet `shop/checkout-worker` to generation 2. The StatefulSet controller then deleted `checkout-worker-0` (`SuccessfulDelete`), and the pod's container stopped normally (`Killing`, "Stopping container worker"). This was a rollout, not an eviction or OOM kill.
- 15:40:52: The StatefulSet controller created the replacement pod, and the scheduler rejected it with `FailedScheduling`: `0/1 nodes are available: 1 Insufficient memory`.
- The pod has been Pending since then. It has no containers running, so there are no logs (the log query returned 0 entries).

**Why it doesn't fit**
- The worker container requests `memory: 32Gi` and limits `memory: 64Gi` (cpu request 10m, limit 100m). This is in the `last-applied-configuration` that ArgoCD applied.
- The only node, `<node>` (m7g.xlarge), has 15031248Ki (about 14.3Gi) allocatable memory. Its other pods request about 2.3Gi in total, so there is no way to fit 32Gi.
- `payments-api-0`, the other pod in the namespace, runs on that same node with a 16Mi request and is healthy (Running, Ready, 0 restarts). It is not affected.

**Possible causes (ranked)**
1. The memory request in the Git manifest is wrong. `32Gi` is most likely a unit typo for something like `32Mi` (payments-api uses `16Mi` / `32Mi`). This is a hypothesis; I could not read the previous revision to confirm what changed.
2. The worker really does need about 32Gi, and the node pool is too small for it.

**Fix**
- Preferred: change the memory request and limit in the Git source for the `ai-portfolio-shop` ArgoCD app to a value that is actually needed. The node has about 12Gi free after existing pods, so the value must fit within that. Let ArgoCD sync. Confirm the correct value with the team that owns the worker.
- If 32Gi is really needed: add capacity that can hold it, such as a node with at least about 33Gi allocatable (e.g. m7g.4xlarge, 64 GiB). Then leave the request as is.
- Do not fix this only with `kubectl edit`. If ArgoCD auto-sync or self-heal is on, it will revert the change. I could not read the ArgoCD Application object to check this, because the Argo CRD is not available to this tool.

**Other notes**
- The StatefulSet deleted the old pod before the new one could be scheduled, so the outage started at the moment of the sync. Future changes to resource requests will cause the same gap. Check that the new spec fits before syncing.
- I could not check whether anything downstream of the worker is failing. Its work queue and the `payments-api` calls it makes were not checked.

## Tool calls

- `kubernetes_tabular_query` success: filter: kubectl get deployments columns=''NAME:.metadata.name,REPLICAS:.spec.replicas,AVAIL:.status.availableReplicas,IMAGE:.spec.template.spec.containers[0].image,GEN:.metadata.generation,OBS:.status
- `kubernetes_tabular_query` success: filter: kubectl get pods columns=''NAME:.metadata.name,STATUS:.status.phase,READY:.status.containerStatuses[0].ready,RESTARTS:.status.containerStatuses[0].restartCount,REASON:.status.containerStatuses
- `kubernetes_jq_query` success: jq query: kubectl get events | jq ''.items[] | select(.lastTimestamp // .eventTime // "" | tostring | test("2026-12-24T1[4-6]")) | {t: (.lastTimestamp // .eventTime), obj: (.involvedObject.kind + "/" 
- `kubernetes_jq_query` success: jq query: kubectl get pods | jq ''{name: .metadata.name, phase: .status.phase, conditions: .status.conditions, containers: [.spec.containers[] | {name, image, requests: .resources.requests, limits: .r
- `kubernetes_jq_query` success: jq query: kubectl get nodes | jq ''.items[] | {name: .metadata.name, capacity: .status.capacity, allocatable: .status.allocatable, ready: (.status.conditions[] | select(.type=="Ready") | .status), tai
- `kubernetes_jq_query` success: jq query: kubectl get statefulsets | jq ''.items[] | {name: .metadata.name, replicas: .spec.replicas, gen: .metadata.generation, observed: .status.observedGeneration, ready: .status.readyReplicas, upd
- `kubernetes_jq_query` success: jq query: kubectl get pods | jq ''{pods: [.items[] | {ns: .metadata.namespace, name: .metadata.name, phase: .status.phase, requests: [.spec.containers[] | .resources.requests.memory // "none"]}]}'' (n
- `kubernetes_jq_query` success: jq query: kubectl get controllerrevisions | jq ''.items[] | {name: .metadata.name, rev: .revision, created: .metadata.creationTimestamp, mem: [.data.spec.template.spec.containers[]? | {name, requests:
- `kubernetes_jq_query` success: jq query: kubectl get pods | jq ''.items[] | select(.metadata.name=="checkout-worker-0") | {phase: .status.phase, message: .status.conditions, events: null}'' (namespace=shop, label_selector=None, fie
- `kubernetes_jq_query` success: jq query: kubectl get statefulsets | jq ''.items[] | select(.metadata.name=="checkout-worker") | {managedFields: [.metadata.managedFields[]? | {manager, operation, time, fieldsV1: (.fieldsV1 | keys)}]
- `kubernetes_jq_query` success: jq query: kubectl get applications.argoproj.io | jq ''.items[] | {name: .metadata.name, ns: .metadata.namespace, repo: .spec.source.repoURL, path: .spec.source.path, targetRevision: .spec.source.targe
- `kubernetes_jq_query` success: jq query: kubectl get configmaps | jq ''.items[] | select(.metadata.name=="checkout-worker" or .metadata.name=="checkout-config") | {name: .metadata.name, kind: .kind, keys: (.data // {} | keys), crea
- `fetch_pod_logs` no_data: Fetch Logs (pod=checkout-worker-0, namespace=shop)
