# 04_slow_batches · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T12:34:18Z, 44.4 s, 6 model calls. Tools: fetch_pod_logs x3, kubernetes_jq_query x8, kubernetes_tabular_query x2.

## Question

Checkout batches processed by the worker in the shop namespace have been slow since around 12:20 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- WORK_UNITS in ConfigMap checkout-config was raised from 50000 to 100000000, which the 100m CPU limit cannot sustain
- Proposes restoring the setting; raising the CPU limit alone is not the fix

## Answer

**Root cause:** the `checkout-worker` batch computation was raised from 50,000 to 100,000,000 work units in the `checkout-config` ConfigMap. The worker's 100m CPU limit can't run that workload in a reasonable time, so each batch now takes about 2 minutes.

**Evidence**
- `checkout-config` (namespace `shop`) has `WORK_UNITS: "100000000"`. Its last update was by `argocd-controller` at 12:28:55Z, and its `last-applied-configuration` carries the same value, so the change came from the Git/Argo source.
- The worker reloads config every cycle. Its log shows `configuration loaded ... WORK_UNITS: "50000"` at 12:18:41, then `WORK_UNITS: "100000000"` at 12:29:42.
- Before 12:29:42 every batch took 4 ms. After that:
  - 12:31:47: `slow batch`, `duration_ms: 125062` (threshold 2000)
  - 12:34:06: `slow batch`, `duration_ms: 128998`
- The container has `limits.cpu: 100m`. A 2,000× increase in work at 0.1 CPU is consistent with the observed ~2 minute batches. This is a hypothesis from the numbers, not a profiled measurement.
- Worker logs show no dependency errors. `payments-api-0` is Ready with 0 restarts, and returned no log lines in the window (only a startup line at 08:44).
- Node `<node>` reports no memory, disk, or PID pressure.

**Timing discrepancy:** you said slowness began around 12:20. The logs show normal 4 ms batches until 12:29:32, and the first slow batch at 12:31:47. The worker pod was also recreated at 12:18:37Z, before the config change. If the 12:20 time comes from a dashboard or alert, check its source. I can't reconcile it with these logs.

**What to change**
1. Revert `WORK_UNITS` to `50000` in the Git source of `checkout-config` and let Argo sync. Don't `kubectl edit` the ConfigMap: Argo may revert it, though I couldn't verify the sync policy because the Argo toolset isn't configured. The running worker picks up the new value within one cycle (about 10 s). The batch already in progress (about 2 min) finishes first.
2. If 100,000,000 units is intended, the 100m CPU limit is the mismatch. Raise `resources.limits.cpu` in the StatefulSet to match the expected batch time, and confirm the new duration against the `slow batch` warning.
3. Add a review or CI check on `WORK_UNITS` in `checkout-config`, and alert on the worker's `slow batch` warning so this is caught before it hits production.

**Impact**
- **Affected:** `checkout-worker-0`. Its own `slow batch` warnings (duration 125 s and 129 s) are the evidence.
- **Checked, healthy:** `payments-api-0` (Ready, 0 restarts, no dependency errors in the worker's logs; the pod has no logs in this window). Node `<node>` (no pressure conditions).
- **Changed for another reason:** `checkout-worker-0` was recreated at 12:18:37Z with the same StatefulSet revision and restart count 0. No events in `shop` explain why, and it happened before the config change. The new instance ran normally with 50,000 units.
- **Not checked:** downstream consumers of the batch output. Whether downstream checkouts are delayed is unverified.

**Logs queried:** `checkout-worker-0` from 11:30 to 12:34:19 UTC (142 lines, all shown, no filter). `payments-api-0` from 11:30 to 12:34:19 UTC (0 lines).

