# 10_restart_liveness · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T11:24:49Z, 34.9 s, 5 model calls. Tools: bash x3, fetch_pod_logs x2, kubernetes_jq_query x1, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 11:12 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The kubelet restarts the container because an added HTTP liveness probe targets port 8080, where the worker serves nothing
- Proposes removing or correcting the probe

## Answer

**Root cause: the liveness probe targets a port that `checkout-worker` never opens, so kubelet kills the container every ~70 seconds.**

The pod is `shop/checkout-worker-0`, owned by StatefulSet `checkout-worker`.

**Evidence**
- The StatefulSet defines `livenessProbe: httpGet /healthz on port 8080` with `initialDelaySeconds: 10` and `periodSeconds: 10`.
- Events show `Unhealthy: Liveness probe failed: Get "http://<ip>:8080/healthz": dial tcp <ip>:8080: connect: connection refused`, followed by `Killing: Container worker failed liveness probe, will be restarted`.
- `Last State`: `Reason: Error`, `Exit Code: 137`, Restart Count 2. The 137 is consistent with a forced kill after the kubelet's liveness-triggered stop, not with OOM (`OOMKilled` is not the reason).
- The code in `checkout-code-5mdb7dkbgb` (`worker.py`) is a batch loop only. It makes outbound calls to the payments service's `/healthz` but never binds or listens on port 8080. The probe can therefore never succeed.
- Logs for `checkout-worker-0` (11:00–11:25, all 28 entries shown) show normal processing: `checkout-worker starting` → `configuration loaded` → `processing batch` / `batch processed` (duration_ms 4), then the process is killed and restarted. There are no payments-api connection errors and no crash traces.
- The pod is `Ready: True` between kills because there is no readiness probe, so it looks healthy in `kubectl get pods` until the next kill.

**Timeline (UTC)**
- 11:20:59: ArgoCD (`argocd-controller`) updated the StatefulSet. The StatefulSet controller deleted `checkout-worker-0` (`SuccessfulDelete`).
- 11:21:30: Pod recreated (`SuccessfulCreate`, revision `checkout-worker-5dc4d9cd84`).
- About 11:22:5x onward: liveness probe fails repeatedly, and the container is killed and restarted.
- I found no events or logs at 11:12, which is the time you reported. The earliest evidence I have is the 11:20:59 sync. The pod's earlier incarnation has no retrievable logs, so I cannot confirm what happened before 11:20:59.
- I could not see the previous StatefulSet revision to confirm whether the probe was added or changed in that sync. `controllerrevisions` is forbidden for the Holmes service account.

**Blast radius**
- **Affected:** `checkout-worker-0`, with `Unhealthy` and `Killing` events tied to the probe.
- **Checked, healthy:** `payments-api-0` is Running with 0 restarts. I checked its status but did not read its logs.
- **Not checked:** other consumers of checkout-worker output.

**Fix**
1. Fix it in git, since the app is managed by ArgoCD (the tracking annotations show this). Pick one:
   - Remove the `livenessProbe` block, or
   - Replace it with a probe that matches what the worker actually does, e.g. an `exec` probe, or have `worker.py` start a small HTTP server on 8080 that serves `/healthz` from a thread.
2. Also consider adding a `readinessProbe`, so the pod is not marked Ready when it is not healthy.
3. A direct `kubectl patch` to remove the probe would work temporarily, but ArgoCD will revert it if self-heal is enabled. Commit the change and sync instead.

