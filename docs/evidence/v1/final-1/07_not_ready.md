# 07_not_ready · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T10:56:31Z, 40.5 s, 6 model calls. Tools: fetch_pod_logs x2, kubernetes_jq_query x11, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has not been ready since around 10:48 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- An added HTTP readiness probe targets port 8080, where the worker serves nothing
- Proposes removing or correcting the probe

## Answer

**Root cause:** `checkout-worker-0` is NotReady because its readiness probe targets `http://<pod>:8080/healthz`, and nothing in the container listens on port 8080. Every probe gets `connection refused`, so the pod can never become Ready. The worker itself is running and processing batches.

**Evidence**
- Pod `checkout-worker-0` (shop): Running, restarts 0, `Ready=False`, reason `ContainersNotReady: [worker]`.
- Events: `Unhealthy` (Warning) for `Pod/checkout-worker-0`: `Readiness probe failed: Get "http://<ip>:8080/healthz": dial tcp <ip>:8080: connect: connection refused` (at 10:56:33 and again at 10:56:43).
- `worker.py` in ConfigMap `checkout-code-5mdb7dkbgb` only makes outbound calls (urllib) to the payments service. It never starts an HTTP server.
- Worker logs (last 60 min, all 5 lines, current pod only): `checkout-worker starting`, `configuration loaded`, `processing batch` / `batch processed` at 10:56:26–10:56:36. No dependency errors, so the payments check passes.
- StatefulSet `checkout-worker`: `readinessProbe.httpGet /healthz:8080` in the `worker` container, `availableReplicas: 0`. It has no liveness probe, so the container is never restarted, it just stays NotReady.

**Timing:** The visible rollout started at 10:55:51 (`SuccessfulDelete` for the old pod, `Killing` by kubelet). ArgoCD (`argocd-controller`) updated the StatefulSet to generation 10. The new pod (`controller-revision-hash` checkout-worker-64565b49, replacing checkout-worker-55986ffc6f) was created at 10:56:21. Both the old and new revision specs are needed to confirm the probe was added in this sync; I couldn't read controllerrevisions (Forbidden for the Holmes service account). I found no events or logs from around 10:48, so I could not verify what happened then. The 10:55:51 sync is the earliest change I can see.

**Blast radius**
- **Affected:** `checkout-worker-0` (`Unhealthy` readiness failures, quoted above). The `checkout-worker` headless Service has its only endpoint `<ip>:8080` in `notReady`.
- **Checked, healthy:** `payments-api-0` (Ready, no restarts, no readiness probe defined). Its logs for the last hour were empty, so I could not confirm its health from logs.
- **Not checked:** Other consumers of `checkout-worker` (none were found in shop's Services or Endpoints; I did not check other namespaces), and whether ArgoCD reports the app as Degraded/Progressing because of this.

**Fix** (pick one):
1. **Remove the readiness probe** (simplest, matches what the worker is: a batch process with no HTTP endpoint). In the Git source for the `checkout-worker` StatefulSet (ArgoCD app `ai-portfolio-shop`), delete the `readinessProbe` block from the `worker` container, commit, and sync. Removing it only with `kubectl patch` will be reverted by ArgoCD if self-heal is on.
2. **Make the probe match the code.** Add a small HTTP server on 8080 that serves `/healthz` in `worker.py`, then keep the probe. This changes the `checkout-code` ConfigMap hash, so it rolls the pod again.
3. Avoid an exec probe unless the worker writes a heartbeat file, which it doesn't today.

Once the probe is fixed, the pod should go Ready after the next rollout (`initialDelaySeconds` 10 + the 10s probe period, if you keep it).

