# 10_restart_liveness · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T13:32:53Z, 35.0 s, 5 model calls. Tools: fetch_pod_logs x1, kubernetes_jq_query x8, kubernetes_tabular_query x1.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 13:19 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The kubelet restarts the container because an added HTTP liveness probe targets port 8080, where the worker serves nothing
- Proposes removing or correcting the probe

## Answer

**Why it's restarting:** the liveness probe checks an HTTP endpoint that the worker never serves, so the kubelet kills the container every few minutes.

**Confirmed evidence**
- Probe in the StatefulSet `checkout-worker` (shop): `httpGet /healthz` on port 8080, `initialDelaySeconds: 10`, `periodSeconds: 10`, `failureThreshold: 3`.
- Events on `Pod/checkout-worker-0`:
  - `Unhealthy` (Warning) at 13:32:52: `Liveness probe failed: Get "http://<ip>:8080/healthz": dial tcp <ip>:8080: connect: connection refused`
  - `Killing` at 13:32:52: `Container worker failed liveness probe, will be restarted`
- Container status: `restartCount: 3`. Last termination `exitCode: 137`, `reason: Error`, which is the SIGKILL from the failed liveness probe.
- The worker code (`worker.py` in ConfigMap `checkout-code-5mdb7dkbgb`) is a batch loop only. It makes no `/healthz` server, and nothing in its code listens on 8080.
- Pod logs show normal batch processing ("batch processed", ~4 ms), then "checkout-worker starting" again at 13:31:26 and 13:32:26. There are no application errors before each restart. The process is healthy; the probe is what fails.

**Checked, healthy**
- `payments-api-0`: Running, Ready, 0 restarts. The worker's dependency check against payments has no failure entries in its logs.
- ConfigMaps `checkout-config` and `checkout-code-5mdb7dkbgb`: no config problem found.

**Timing:** I found no shop-namespace events or pod history before 13:28:51, so I could not confirm anything happening at 13:19. The first event is the StatefulSet controller deleting `checkout-worker-0` at 13:28:51, with a recreate at 13:29:22. I could not see what triggered that delete (rollout, manual action, or node event). The StatefulSet is at generation 22 with `currentRevision == updateRevision`, and it is managed by ArgoCD (tracking id `ai-portfolio-shop:apps/StatefulSet:shop/checkout-worker`).

**Fix (pick one)**
1. **Remove the liveness probe** if the worker has no need to be restarted on health. This is the simplest fix for a batch worker.
2. **Use a process-based or heartbeat probe.** Have `worker.py` touch a file each cycle and use an `exec` probe that checks the file's age. This only works if you also change the code.
3. **Add a real HTTP `/healthz` endpoint on 8080** to `worker.py`. The `checkout-worker` Service already exposes port 8080, so this may be what was intended.

Because ArgoCD manages this resource, make the change in the Git source and sync. A manual patch will likely be reverted by self-heal. For a quick stop-gap, you can remove the probe with `kubectl -n shop patch statefulset checkout-worker --type=json -p='[{"op":"remove","path":"/spec/template/spec/containers/0/livenessProbe"}]'`. This recreates the pod, and ArgoCD may revert it.

**Not checked:** other workloads in `shop`, node health, and any downstream effect on checkout orders. I have no data on those.

