# 02_restart_memory · release-check

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T15:29:16Z, 25.3 s, 5 model calls. Tools: bash x3, fetch_pod_logs x1, kubernetes_jq_query x1, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 15:27 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The container is OOMKilled: BATCH_SIZE was raised from 100 to 20000, beyond the 64Mi memory limit
- Proposes restoring the batch size, or a limit that holds it

## Answer

**Root cause: the worker's batch size is too large for its 64Mi memory limit, so the kernel OOM-kills it on every cycle.**

**Evidence**
- `checkout-worker-0` (StatefulSet `checkout-worker`, ns `shop`): `Last State` and `State` are both `Terminated`, `Reason: OOMKilled`, `Exit Code: 137`. Restart Count is 3. Events show `BackOff` ("Back-off restarting failed container worker").
- Limits: `memory: 64Mi`, `cpu: 100m`. Requests: `memory: 32Mi`.
- ConfigMap `checkout-config` sets `BATCH_SIZE: 20000` and `WORK_UNITS: 50000`.
- The worker source (ConfigMap `checkout-code-5mdb7dkbgb`, `worker.py`) allocates `batch = b"x" * (batch_size * RECORD_BYTES)` with `RECORD_BYTES = 4096`.
- 20000 × 4096 = 81,920,000 bytes ≈ 78 MiB. That allocation alone exceeds the 64 MiB limit before the Python interpreter's own memory is counted.
- Logs for 15:20–15:30 UTC (limit 200, 4 entries returned, all shown): `configuration loaded` (BATCH_SIZE 20000), then `processing batch batch_size=20000`, then nothing. The process dies during that allocation. Logs from the previous container could not be retrieved (containerd error).

**Timeline**
- The ConfigMap, the StatefulSet and the pod were all created between 15:16:45 and 15:16:46.
- The crash loop shows in the last logs at 15:28:42–15:28:47.
- I could not pin the exact first OOM time, so "around 15:27" is consistent with the data but not separately confirmed.

**Other checks**
- Not the payments dependency: the worker's logs show no `dependency payments-api unreachable` errors. `payments-api` StatefulSet shows 1/1 ready; I did not look at its pods further.
- `kubectl top` is unavailable (Metrics API not available), so I could not read live memory usage.

**Fix options (pick one)**
1. **Lower `BATCH_SIZE` (recommended).** The worker re-reads config every cycle, so no restart is needed. A value around 1000 uses about 4 MiB for the batch. Anything up to roughly 8000 (about 32 MiB) still fits under 64Mi with some headroom.
2. **Keep `BATCH_SIZE=20000` and raise the memory limit** to at least `128Mi`, and raise the request to match (for example `96Mi`). The batch needs about 78 MiB plus interpreter overhead.

**Where to change it**
- The ConfigMap and StatefulSet carry ArgoCD tracking annotations (`argocd.argoproj.io/tracking-id: ai-portfolio-shop:...`). Make the change in the Git source for the `ai-portfolio-shop` app, not with a live `kubectl edit`. I did not verify whether ArgoCD auto-sync/self-heal is enabled, so a live edit may be reverted.
- Option 1 takes effect within about a minute of the ConfigMap update. Option 2 requires the StatefulSet to roll `checkout-worker-0`.

## Tool calls

- `kubernetes_tabular_query` success: filter: kubectl get pods columns=''NAME:.metadata.name,STATUS:.status.phase,RESTARTS:.status.containerStatuses[0].restartCount,NODE:.spec.nodeName,STARTED:.status.startTime'' (namespace=shop, label_se
- `kubernetes_tabular_query` success: filter: kubectl get deployments columns=''NAME:.metadata.name,READY:.status.readyReplicas,REPLICAS:.spec.replicas,IMAGE:.spec.template.spec.containers[0].image'' (namespace=shop, label_selector=, fiel
- `fetch_pod_logs` success: Fetch Logs (pod=checkout-worker-0, namespace=shop)
- `bash` success: kubectl describe pod checkout-worker-0 -n shop; echo ---; kubectl get events -n shop --field-selector involvedObject.name=checkout-worker-0 --sort-by=.lastTimestamp; echo ---; kubectl get statefulset 
- `kubernetes_jq_query` success: jq query: kubectl get events | jq ''.items[] | select(.lastTimestamp >= "2026-12-24T15:00:00Z" or .metadata.creationTimestamp >= "2026-12-24T15:00:00Z") | {t: (.lastTimestamp // .metadata.creationTime
- `bash` error: kubectl get configmap checkout-config -n shop -o yaml; echo ---; kubectl get statefulset checkout-worker -n shop -o yaml | grep -v -E "^\s*(uid|resourceVersion):"; echo ---; kubectl get configmaps -n  — Error: Command "kubectl get configmap checkout-config -n shop -o yaml; echo ---; kubectl get statefulset checkout-worker -n shop -o yaml | grep -v -E "^\s*(uid|resourceVersion):"; echo ---; kubectl ge
- `bash` success: kubectl get configmap checkout-code-5mdb7dkbgb -n shop -o jsonpath='{.data}' | head -c 4000; echo; echo ---; kubectl top pod -n shop 2>&1 | head -20
