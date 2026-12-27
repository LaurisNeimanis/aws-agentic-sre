# 07_not_ready · targeted

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T09:21:05Z, 38.9 s, 7 model calls. Tools: fetch_pod_logs x1, kubernetes_jq_query x11, kubernetes_tabular_query x3.

## Question

The checkout worker in the shop namespace has not been ready since around 09:20 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- An added HTTP readiness probe targets port 8080, where the worker serves nothing
- Proposes removing or correcting the probe

## Answer

**Root cause:** the readiness probe is wrong for this worker. The pod is running, but it never becomes Ready because its probe checks an HTTP endpoint that the app never serves.

- **Probe:** the StatefulSet `shop/checkout-worker` has `readinessProbe: httpGet /healthz :8080`. Argo CD applied this at 09:20:25 (generation 2, tracking id `ai-portfolio-shop:apps/StatefulSet:shop/checkout-worker`).
- **Code:** `worker.py` (ConfigMap `checkout-code-5mdb7dkbgb`) is a batch loop. It opens no listener on port 8080 and has no `/healthz` route.
- **Events:** `checkout-worker-0` has `Unhealthy` warnings (count 2, last at 09:21:17): `Readiness probe failed: Get "http://<ip>:8080/healthz": dial tcp <ip>:8080: connect: connection refused`.
- **Process health:** the container is Running with 0 restarts. Logs from 09:00 to 09:21:07 UTC show `checkout-worker starting`, `configuration loaded`, and `processing batch` at 09:21:00–09:21:01. No dependency or config errors appeared. I fetched the pod's logs with limit 100; the tool reported 5 entries before filtering and showed 3.
- **Impact:** `checkout-worker-0` is Ready=False, the StatefulSet has `availableReplicas: 0`, and the headless Service `checkout-worker` has no ready endpoint. I did not check anything that calls this service, so I cannot say what downstream work is affected.
- **Timeline:** Argo CD replaced the old pod at 09:20:25 (`SuccessfulDelete`) and the new pod (`controller-revision-hash` `checkout-worker-64565b49`) was created at 09:20:56. That new revision's template carries the httpGet probe. I could not read the previous revision (`controllerrevisions` is forbidden for the Holmes service account), so I cannot confirm whether the probe was newly added.
- **Payments dependency:** `payments-api-0` is Ready, and the worker's startup dependency check passed without logging an error.

**Fix (pick one):**
1. **Recommended:** remove the `readinessProbe` block from the checkout-worker manifest in git and let Argo CD sync it. The pod should become Ready once it starts. If the probe was added in the last commit, reverting that commit is the cleanest rollback.
2. Add a real HTTP health endpoint on port 8080 at `/healthz` to `worker.py`, then keep the probe. This needs a code change and a new ConfigMap rollout.
3. Do not hand-edit the StatefulSet with `kubectl`. Argo CD will revert it on the next sync.

