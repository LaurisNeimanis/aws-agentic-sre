# 07_not_ready · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T11:55:50Z, 41.6 s, 7 model calls. Tools: aws___run_script x1, bash x8, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has not been ready since around 11:55 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- An added HTTP readiness probe targets port 8080, where the worker serves nothing
- Proposes removing or correcting the probe

## Answer

**Why it's not ready:** the readiness probe is checking something the worker never serves. The pod is healthy; the probe is wrong.

- `checkout-worker-0` (ns `shop`, node `<node>...`) is `Running` with 0 restarts, but `Ready: False`. It started at 11:55:40 UTC.
- The StatefulSet `checkout-worker` has `availableReplicas: 0`, `updatedReplicas: 1`, and `updateRevision` `checkout-worker-64565b49` differs from `currentRevision` `checkout-worker-55986ffc6f`. The new revision was rolled out at about 11:55.
- The probe is `httpGet :8080/healthz`. The event `Unhealthy: Readiness probe failed: Get "http://<ip>:8080/healthz": dial tcp ...:8080: connect: connection refused` is the probe failing on a port nothing is listening on.
- `/app/worker.py` (ConfigMap `checkout-code-5mdb7dkbgb`) has no HTTP server, and nothing in it binds port 8080. It is a batch loop that sleeps and logs.
- The container logs show it working: "configuration loaded", then "processing batch" and "batch processed" every ~10s, with no errors. No OOM, no crash, no restarts. The dependency check against `payments-api` also logs no failure.
- The Argo CD app `ai-portfolio-shop` is `Synced` to revision `4c43b5c4...` but `Progressing`. That is probably because the StatefulSet never becomes ready. This is an inference, not confirmed.
- The `Killing` and `SuccessfulDelete` events are the StatefulSet controller replacing the pod for the rollout. They are not evictions or OOM kills.

**Fix options:**

1. **Preferred: remove the `readinessProbe` block** from the `checkout-worker` StatefulSet in the Git source for `ai-portfolio-shop`, then sync. The worker has no health endpoint, so the probe can never pass.
2. **Or make the probe match the app.** Add a `/healthz` HTTP listener on 8080 to `worker.py`, which means a new ConfigMap hash and a new rollout. Alternatively, use an `exec` probe that checks something the worker actually writes.
3. **Don't patch the live object with kubectl.** If Argo CD auto-sync/self-heal is on (I didn't verify this), it will revert the change. Make the change in Git.

**Not verified:**
- I could not read the ControllerRevisions (`Forbidden` for `controllerrevisions.apps` in `shop`), so I can't confirm whether this probe was added in the 11:55 sync or existed before.
- I did not check other consumers of `checkout-worker`. Nothing here shows a downstream impact.
- To let me check the rollout diff, grant the Holmes service account `list` on `controllerrevisions` in `apps`; see https://holmesgpt.dev/data-sources/permissions/.

