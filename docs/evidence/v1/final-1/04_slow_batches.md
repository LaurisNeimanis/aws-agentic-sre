# 04_slow_batches · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T10:31:14Z, 35.2 s, 5 model calls. Tools: fetch_pod_logs x2, kubernetes_jq_query x6, kubernetes_tabular_query x3.

## Question

Checkout batches processed by the worker in the shop namespace have been slow since around 10:18 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- WORK_UNITS in ConfigMap checkout-config was raised from 50000 to 100000000, which the 100m CPU limit cannot sustain
- Proposes restoring the setting; raising the CPU limit alone is not the fix

## Answer

**Cause: a config change set `WORK_UNITS` from `50000` to `100000000`, which makes each batch about 2,000× more work.**

Timeline correction: the batches were not slow from 10:18. Batches ran in about 4 ms until the config change. The first slow batch was logged at 10:29:17.

**Confirmed facts**
- **10:26:54:** ArgoCD (`argocd-controller`) updated ConfigMap `shop/checkout-config`. `WORK_UNITS` went to `100000000`. The worker logged `WORK_UNITS: 50000` at 10:16:10.
- **10:27:11:** `checkout-worker-0` reloaded config (the worker re-reads settings each cycle, so no restart was needed).
- **10:27–10:29:** the batch computation took 125,658 ms (threshold 2,000 ms). Each cycle is roughly 125 s of compute plus the 10 s sleep. Before the change, a cycle was about 10 s.
- The worker's CPU limit is `100m`, which is likely why 100M iterations take about 2 minutes. This is an inference, not directly confirmed.

**Impact**
- **Affected:** `checkout-worker` (pod `checkout-worker-0`). Evidence: `slow batch` warning, `duration_ms: 125658`, at 10:29:17.
- **Checked, healthy:** `payments-api-0` (no error/warn/timeout lines from 09:30 to 10:31 UTC). Node `<node>` (Ready, no memory, disk, or PID pressure). The worker pod is Ready with 0 restarts.
- **Changed for another reason:** `checkout-worker-0` was created at 10:16:06 by the StatefulSet controller. The namespace has no events, so I could not confirm why it was recreated. Its batches were normal after that.
- **Not checked:** downstream effects on checkout orders. Nothing in this data confirms them.

**Fix**
1. Set `WORK_UNITS` back to `50000` in the Git source for the ArgoCD app that tracks `checkout-config` (the tracking ID suggests `ai-portfolio-shop`). Commit it and sync. Patching the live ConfigMap alone will likely be reverted by ArgoCD self-heal.
2. Confirm whether `100000000` was intended. If the goal is more work per batch, raise the CPU limit or split the work. Otherwise keep the old value.
3. Add a guard against bad values (for example, a maximum `WORK_UNITS`) and alert on `slow batch` log lines.

