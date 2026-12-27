# 02_restart_memory · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T10:00:53Z, 33.3 s, 5 model calls. Tools: fetch_pod_logs x2, kubernetes_jq_query x6, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 09:49 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The container is OOMKilled: BATCH_SIZE was raised from 100 to 20000, beyond the 64Mi memory limit
- Proposes restoring the batch size, or a limit that holds it

## Answer

**Cause: `checkout-worker-0` is being OOM-killed because `BATCH_SIZE` was raised to 20000 and the batch no longer fits its 64Mi memory limit.**

**Confirmed from the data**
- Pod `checkout-worker-0` (StatefulSet `checkout-worker`, namespace `shop`) has restartCount 4. Its last termination is `reason: OOMKilled`, exit code 137. The current run started 10:00:58Z.
- Container limits: memory 64Mi (67,108,864 B), requests 32Mi. There is no probe.
- The worker's code (`checkout-code-5mdb7dkbgb`, `worker.py`) allocates `batch_size * RECORD_BYTES` in one shot, with `RECORD_BYTES = 4096`.
- `checkout-config` has `BATCH_SIZE: 20000` and `WORK_UNITS: 50000`.
- At 10:00:09 the log shows `processing batch batch_size=20000`, and the container was killed at 10:00:10.
- The math: 20000 × 4096 = 81,920,000 B ≈ 78 MiB. That is above the 64Mi limit before counting the Python interpreter, so every batch cycle gets killed.
- `checkout-config` was last updated by `argocd-controller` at 09:57:55Z. Its last-applied config shows `BATCH_SIZE: "20000"`.
- Events: `BackOff` for `checkout-worker-0` (count 3, last at 10:00:11Z). Container `Pulled`, `Created`, `Started` repeat with the restarts.
- Payments dependency: the worker logs show no dependency errors (`payments-api unreachable`) in the window. I did not query the payments pods directly.

**Caveats**
- The user reported restarts from about 09:49, but the ConfigMap change is at 09:57:55Z. I can't see the prior `BATCH_SIZE` value or earlier container logs, so I can't confirm what caused the first restarts. Check ArgoCD sync history or git history for `checkout-config` to see the earlier value.
- The log query returned only the current run's lines, and a 24h filtered search found no matching error lines.

**Fix options**
1. **Revert the batch size (recommended).** Set `BATCH_SIZE` to a value that fits, for example ≤ 8000 (≈ 31 MiB payload). The worker re-reads config every 10s cycle, so no restart is needed. Because `checkout-config` is managed by ArgoCD (tracking-id `ai-portfolio-shop:/ConfigMap:shop/checkout-config`), a direct `kubectl edit` will be reverted on the next sync. Change it in the Git source and sync.
2. **Or raise the memory limit** in the `checkout-worker` StatefulSet, in Git, to at least 128Mi if 20000 is really needed. The payload is ~78 MiB plus interpreter overhead, so 64Mi cannot hold it. The memory request of 32Mi is also below actual usage and should be raised to match.
3. **Verify** after the change: `kubectl get pod checkout-worker-0 -n shop -w` should show no new restarts, and logs should show `batch processed`. Also check that `lastState` no longer reports `OOMKilled`.

