# 02_restart_memory · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T12:17:54Z, 26.9 s, 5 model calls. Tools: bash x3, fetch_pod_logs x1, kubernetes_jq_query x2, kubernetes_tabular_query x1.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 12:09 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The container is OOMKilled: BATCH_SIZE was raised from 100 to 20000, beyond the 64Mi memory limit
- Proposes restoring the batch size, or a limit that holds it

## Answer

**Root cause: `checkout-worker-0` is OOMKilled on every batch because `BATCH_SIZE=20000` needs about 78 MiB, and the container limit is 64Mi.**

**Evidence**
- Pod `shop/checkout-worker-0` (StatefulSet `checkout-worker`) is `OOMKilled` with exit code 137. Restart count is 4, and the last restart finished at 12:17:16. The pod was created at 12:03:32, so the first restart is roughly in the 12:03–12:09 window you mentioned.
- The last log lines before the kill are `configuration loaded` (`BATCH_SIZE=20000`, `WORK_UNITS=50000`) and then `processing batch batch_size=20000`. Nothing after that, which fits an allocation spike.
- `worker.py` (in ConfigMap `checkout-code-5mdb7dkbgb`) does `batch = b"x" * (batch_size * RECORD_BYTES)` with `RECORD_BYTES = 4096`. That is 20000 × 4096 = 81,920,000 bytes ≈ 78 MiB, allocated in one piece.
- The StatefulSet sets `limits.memory: 64Mi` (requests 32Mi). The 78 MiB allocation alone exceeds the limit before Python's own overhead.
- `checkout-config` and the StatefulSet were both created at 08:44:30 and have not changed since. The config was not recently edited. The problem is that the values have always been too large for the limit, and the first batch that runs after start triggers it.

**Ruled out**
- `payments-api-0` on the same node is Running with 0 restarts. The worker's dependency check is not what is failing; the kills are OOM.
- The worker's log messages show no dependency failures.
- I could not read `kubectl top` (Metrics API not available) or ControllerRevisions (RBAC forbids listing them for the Holmes service account), so I could not confirm rollout history or live memory usage.

**Fix (pick one)**
1. **Reduce the batch size.** In `checkout-config`, set `BATCH_SIZE` to about 8000 (≈31 MiB payload, leaves room for the Python baseline in 64Mi). The worker re-reads its settings every cycle, so the new value applies without a restart once the mounted ConfigMap updates. Note that 10000 (≈39 MiB) is likely too tight with the interpreter overhead.
2. **Raise the memory limit.** In the `checkout-worker` StatefulSet, set `limits.memory` to `256Mi` (or at least `128Mi`) and raise the request to match. This keeps `BATCH_SIZE=20000`, but changes the workload's memory footprint.

Both `checkout-config` and the StatefulSet carry Argo CD tracking annotations (`ai-portfolio-shop`), so make the change in the Git source. A direct `kubectl edit` will likely be reverted by Argo CD's sync.

If you can, check the real memory headroom after the change with `kubectl top pod checkout-worker-0 -n shop` once the metrics API is available.

