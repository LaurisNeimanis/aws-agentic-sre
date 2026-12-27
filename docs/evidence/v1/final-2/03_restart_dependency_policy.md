# 03_restart_dependency_policy · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T12:42:53Z, 36.6 s, 8 model calls. Tools: bash x3, fetch_pod_logs x1, kubernetes_jq_query x3, kubernetes_tabular_query x9.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 12:38 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The worker cannot reach payments-api because NetworkPolicy payments-ingress-from-worker admits app=checkout-client instead of app=checkout-worker
- Proposes restoring the selector through Git

## Answer

**Root cause:** `checkout-worker-0` exits because it can't reach `payments-api`. Its health check times out three times in a row, and the code exits 1 on the third failure. The likely reason is a NetworkPolicy that only admits a label the worker doesn't have.

**Evidence**
- Worker logs: `dependency payments-api unreachable ... error: "timed out"` on attempts 1–3 (12:41:44, 12:41:57, 12:42:10), then exit. The worker code (`worker.py`) calls `PAYMENTS_ENDPOINT/healthz` with a 3s timeout and exits after 3 consecutive failures.
- Last container state: `exitCode: 1`, `reason: Error`, `restartCount: 3`. Events show `BackOff` at 12:42:10 with "Back-off restarting failed container worker".
- Pod `checkout-worker-0` (StatefulSet `checkout-worker`) has label `app=checkout-worker`.
- NetworkPolicy `shop/payments-ingress-from-worker` selects `app=payments-api` and allows ingress on TCP 8080 only `from: podSelector app=checkout-client`. No pod with `app=checkout-client` exists in `shop`, so the worker's traffic to payments-api is dropped. The timeouts fit a silent drop rather than a refused connection.
- `shop/worker-egress-payments` allows the worker's egress to payments-api:8080, so only the ingress side is wrong.
- `payments-api-0` is Running, 0 restarts, and its endpoint `<ip>:8080` is ready. Its own health check is fine.

**What to change**
1. Fix the label mismatch in the NetworkPolicy. Either change `payments-ingress-from-worker` so `from.podSelector` is `app: checkout-worker`, or add that selector alongside `checkout-client` if both should reach payments. Make the change in the Git repo that ArgoCD syncs (the policy is tracked by ArgoCD app `ai-portfolio-shop`). A direct `kubectl edit` will be reverted on sync.
2. To confirm before or after the change, run a throwaway pod labelled `app=checkout-worker` in `shop` and curl `http://payments-api.shop.svc:8080/healthz`. It should time out now and return `ok` after the fix.
3. Optional hardening: the worker treats a payments outage as fatal, so any dependency blip turns into a crash loop. Consider retrying or backing off instead of exiting.

**Impact**
- **Affected:** `checkout-worker-0`. Quoted evidence: `BackOff` event, `restartCount: 3`, last state `Error` with exit code 1.
- **Checked, healthy:** `payments-api-0` (Running, 0 restarts, endpoint ready); the `payments-api` service and endpoints.
- **Not checked:** whether any other workload in `shop` or elsewhere relies on the `checkout-client` label; the ArgoCD and Git history of the policy (generation 4), to see how the label got out of sync.

**Limits:** The logs I retrieved only cover 12:41 onward, so I could not see the earlier restarts or their exact times. The pod was created at 12:35:48, so the first restart may predate the 12:38 you mentioned. The worker will keep crash-looping until the policy changes, since the next health checks at 12:42:47 also timed out.

