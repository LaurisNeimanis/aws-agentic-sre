# 09_restart_dependency_name · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T13:16:55Z, 20.4 s, 5 model calls. Tools: bash x3, fetch_pod_logs x2, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 13:04 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- PAYMENTS_ENDPOINT names payment-api.shop.svc, which does not exist (the Service is payments-api)
- Proposes correcting the setting

## Answer

**Cause:** `checkout-worker-0` (StatefulSet `checkout-worker`, namespace `shop`) exits on purpose because its payments dependency hostname is misspelled. Config is `PAYMENTS_ENDPOINT=http://payment-api.shop.svc:8080`, but the Service is `payments-api`. No `payment-api` Service exists in any namespace, so the lookup fails.

**Evidence:**
- Worker logs (13:16:33–13:16:53): `dependency payments-api unreachable`, `attempt` 1 to 3, `error: "name resolution failed"`.
- Worker code: after 3 consecutive failed checks it calls `sys.exit(1)`. The pod then shows `Reason: Error, Exit Code: 1` and `Back-off restarting failed container worker`.
- ConfigMap `checkout-config` has `PAYMENTS_ENDPOINT: http://payment-api.shop.svc:8080`.
- Services in `shop`: `checkout-worker` and `payments-api` only. `payments-api` is the real one, with endpoint `<ip>:8080`.
- Pod restart count is 3, and the pod was created 13:02:34.

**Fix:**
1. Change `PAYMENTS_ENDPOINT` to `http://payments-api.shop.svc:8080` in `checkout-config`.
2. The ConfigMap is tracked by ArgoCD (`argocd.argoproj.io/tracking-id: ai-portfolio-shop:/ConfigMap:shop/checkout-config`), and the typo is in its last-applied config. Make the change in the Git source, or ArgoCD may revert a direct edit if self-heal is on. I did not verify the ArgoCD sync policy.
3. The worker re-reads its config every cycle, but it is currently in crash-loop backoff. The next container start will pick up the new value. A `kubectl delete pod checkout-worker-0 -n shop` forces it sooner.
4. Optional: `PAYMENT_API_URL` points to an external host (`https://payments.shop.example/v2`). The worker only checks that it is set, so it is not the cause, but confirm it is correct.

**Impact:**
- **Affected:** `checkout-worker-0`. Its events show `BackOff`, and its logs show the failing dependency check.
- **Checked, healthy:** `payments-api-0` is `Running`, 1/1, 0 restarts. Its log query returned no lines, so its own health is inferred from the pod status only.
- **Not checked:** downstream order or payment processing that depends on the worker. I did not check it.

