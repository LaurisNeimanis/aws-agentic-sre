# 04_slow_batches · targeted

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T09:16:16Z, 25.0 s, 5 model calls. Tools: fetch_pod_logs x2, kubernetes_jq_query x7.

## Question

Checkout batches processed by the worker in the shop namespace have been slow since around 09:11 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- WORK_UNITS in ConfigMap checkout-config was raised from 50000 to 100000000, which the 100m CPU limit cannot sustain
- Proposes restoring the setting; raising the CPU limit alone is not the fix

## Answer

**Cause:** A config change in the `checkout-config` ConfigMap raised `WORK_UNITS` from 50000 to 100000000. Each batch now does about 2000x more CPU work, so batches take about 131 s instead of about 4 ms.

**Evidence**
- `checkout-config` was updated by `argocd-controller` at 2026-12-24 09:11:15Z. Its `WORK_UNITS` value is now `100000000`.
- `checkout-worker-0` logged `configuration loaded` with `WORK_UNITS: "50000"` at 09:07:35. It logged `configuration loaded` with `WORK_UNITS: "100000000"` at 09:11:25. The worker re-reads its config every cycle, so no restart was needed.
- Before the change, batches took 4 ms. After it, the logs show `slow batch` warnings with `duration_ms` 131751 (09:13:37) and 131700 (09:15:59), against a 2000 ms threshold.
- The worker's code computes `sum(i*i for i in range(WORK_UNITS))` on every batch. The container's CPU limit is `100m`, which is likely why 1e8 iterations take over two minutes. This is my inference, not something I measured.
- The worker's cycle is 10 s of sleep plus the batch time. Throughput dropped from about one batch every 10 s to one every ~140 s.
- The worker reported no dependency errors in the window. `payments-api-0` logs show no error, warn, or timeout lines from 08:30Z to now.
- Namespace `shop` has no Kubernetes events, and both pods show 0 restarts.

**Impact**
- **Affected:** `checkout-worker-0`, with `slow batch` warning lines (duration 131 s vs 2 s threshold).
- **Checked, healthy:** `payments-api-0` (no error lines in logs), `checkout-worker` Service and StatefulSet (1/1 ready, no restarts).
- **Not checked:** downstream consumers of the batch output. I have no evidence of customer or data impact beyond the slowdown.

**Fix**
1. Set `WORK_UNITS` back to `50000` in the Git source for `checkout-config`, then sync in Argo CD. The worker picks it up on the next cycle without a restart.
2. Avoid a direct `kubectl edit` of the ConfigMap. Argo CD will likely revert it if self-heal is on (unverified; I could not read the Argo CD application).
3. Find out what set `100000000` and whether that was intentional, using the commit or PR that changed `checkout-config`. I can't see Git or Argo CD from here.
4. Longer term:
   - Add bounds validation for `WORK_UNITS` in `worker.py`, or stop using it as a load knob.
   - Alert on `slow batch` log lines.
   - Consider a CI check that rejects large changes to these values.

