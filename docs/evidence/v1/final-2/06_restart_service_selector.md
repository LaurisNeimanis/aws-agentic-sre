# 06_restart_service_selector · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T13:01:51Z, 27.2 s, 6 model calls. Tools: bash x4, fetch_pod_logs x3, kubernetes_tabular_query x3.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 12:59 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The payments-api Service selects app=payments, which matches no Pod (the Pods carry app=payments-api), so the name does not resolve
- Proposes restoring the selector

## Answer

**Root cause:** the `payments-api` Service selects pods with `app: payments`, but the payments pod is labeled `app: payments-api`. The Service has no endpoints, so `payments-api.shop.svc` doesn't resolve for the worker, and the worker exits.

**Evidence**
- `checkout-worker-0` (StatefulSet `checkout-worker`, node <node>) is `Running` but `0/1` Ready, with `Restart Count: 3`. Last state: `Error`, exit code 1. Events show `BackOff` ("Back-off restarting failed container worker").
- Worker logs, 13:01:35–13:01:55 (6 log lines total in the 12:50–13:02 window):
  - `dependency payments-api unreachable, attempt 1/2/3, error: "name resolution failed"`
  - The worker reads `PAYMENTS_ENDPOINT=http://payments-api.shop.svc:8080` from `checkout-config`.
  - The logs for the previous container could not be retrieved, so the same error from earlier restarts is inferred, not directly seen.
- Service `shop/payments-api` (headless, `clusterIP: None`) has selector `{"app":"payments"}`.
- Pod `payments-api-0` (StatefulSet `payments-api`, 1/1 Running, Ready since 08:44) has labels `app=payments-api`.
- `kubectl get pods -n shop -l app=payments` returns no resources.
- `Endpoints/payments-api` in `shop` is empty (`<none>`).

**Impact**
- **Affected:** `checkout-worker-0`. It shows `BackOff` and exit code 1 with the name-resolution error above.
- **Checked, healthy:** `payments-api-0` reports Ready with no restarts. I found no error logs for it in the last hour; it has no logs at all in that window. The problem is the Service selector, not the pod.
- **Not checked:** any other clients of `payments-api.shop.svc`, and other namespaces.

**Fix**
1. Make the Service select the pods that exist. In the Git manifest for `Service/payments-api` in `shop` (ArgoCD tracks it as `ai-portfolio-shop`), change `spec.selector` from `app: payments` to `app: payments-api`. Changing the StatefulSet's pod labels instead would require recreating the StatefulSet, since its selector is immutable.
2. For an immediate workaround, run `kubectl patch svc payments-api -n shop -p '{"spec":{"selector":{"app":"payments-api"}}}'`. ArgoCD will revert this if self-heal is on, so the Git change is still needed.
3. Verify: `kubectl get endpoints payments-api -n shop` should list `<ip>:8080`. Then delete `checkout-worker-0` (or wait for the back-off) to restart it sooner. It should reach Ready.

**Other observation (not the cause):** `checkout-config` also contains `PAYMENT_API_URL=https://payments.shop.example/v2`. The worker failure was on `PAYMENTS_ENDPOINT`, so I did not confirm whether the worker uses that URL.

