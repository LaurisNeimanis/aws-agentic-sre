# 06_restart_service_selector · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T10:44:51Z, 29.3 s, 5 model calls. Tools: fetch_pod_logs x2, kubernetes_jq_query x7, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 10:42 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The payments-api Service selects app=payments, which matches no Pod (the Pods carry app=payments-api), so the name does not resolve
- Proposes restoring the selector

## Answer

**Root cause: the `payments-api` Service selector doesn't match the payments pod, so `payments-api.shop.svc` has no DNS records. The checkout worker exits after three failed dependency checks.**

**Confirmed from the data:**
- `checkout-worker-0` (StatefulSet `checkout-worker`) is in BackOff. Its last exit was code 1 at 10:44:30Z, and it has restarted 3 times.
- Worker logs, 10:30–10:45Z (6 entries, all shown): `dependency payments-api unreachable, error: name resolution failed` on attempts 1, 2 and 3. The worker then exits with code 1. Its code is in ConfigMap `checkout-code-5mdb7dkbgb`: it calls `PAYMENTS_ENDPOINT=http://payments-api.shop.svc:8080/healthz` and exits after 3 failures at 10-second intervals.
- Service `payments-api` (headless, `clusterIP: None`) has `selector: {app: payments}`.
- Pod `payments-api-0` (StatefulSet `payments-api`, Running, Ready, 0 restarts) has label `app: payments-api`. The mismatch is `payments` vs `payments-api`.
- Endpoints `payments-api` has `subsets: null`, so no pod is selected. Without endpoints, the headless Service publishes no A record, which explains the `name resolution failed` error.
- The Service was last updated by `argocd-controller` at 10:42:13Z, shortly before the worker's first failure at 10:44:10Z. Its `last-applied-configuration` contains `selector: {app: payments}`, so the mismatch came from the ArgoCD-managed manifest. The StatefulSet labels did not change.

**Fix:**
1. Change the `payments-api` Service selector to `app: payments-api`. Make the change in the Git source for ArgoCD app `ai-portfolio-shop`, not only with `kubectl`. If auto-sync/self-heal is on, a manual patch will be reverted.
2. Check the Git history for the commit around 10:42Z that changed the selector, and confirm whether `payments` or `payments-api` is the intended label.
3. Verify with `kubectl -n shop get endpoints payments-api`. It should list `<ip>:8080`. Then the worker should stay up on its next start.
4. Don't change the pod labels to `app: payments`. The StatefulSet selector is immutable, so that route would require recreating the StatefulSet.

**Not the cause:**
- `PAYMENT_API_URL=https://payments.shop.example/v2` is loaded but isn't used by the health check. It is not related to this crash.

**Impact:**
- **Affected:** `checkout-worker-0`. Its own events show `BackOff` and its exit reason is `Error` with code 1, caused by the name-resolution failure above.
- **Affected (Service):** `payments-api`. Its endpoints are empty. That is the root cause, not a downstream effect.
- **Checked, healthy:** `payments-api-0`, Running, Ready, 0 restarts. Its own logs were empty for 10:00–10:45Z, which is expected because the code only logs once at startup.
- **Not checked:** the ArgoCD Application and its Git history. The ArgoCD toolset is disabled here, so I could not confirm the commit.

