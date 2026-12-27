# 09_restart_dependency_name · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T11:08:50Z, 29.5 s, 6 model calls. Tools: bash x1, fetch_pod_logs x1, kubernetes_jq_query x9, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 11:05 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- PAYMENTS_ENDPOINT names payment-api.shop.svc, which does not exist (the Service is payments-api)
- Proposes correcting the setting

## Answer

**Cause:** `checkout-worker-0` exits because its config points at a Service name that doesn't exist. The config says `payment-api`, but the Service is `payments-api`.

**Evidence**
- `checkout-config` (ConfigMap) has `PAYMENTS_ENDPOINT: http://payment-api.shop.svc:8080`.
- The only payments Service in the cluster is `payments-api` in `shop` (selector `app=payments-api`, port 8080). A cluster-wide search for "pay" found nothing else.
- Latest run logs (11:08:15–11:08:35, the only container logs I could retrieve):
  - `dependency payments-api unreachable, attempt 1/2/3, error: "name resolution failed"`
- The worker's code (`worker.py` in ConfigMap `checkout-code-5mdb7dkbgb`) exits with status 1 after 3 consecutive failed checks, 10 seconds apart. That gives the ~25-second run and crash loop.
- Pod status: `Running`, `restartCount: 3`, last state `Error`, exit code 1. Events show `BackOff` (Warning) on `checkout-worker-0`.
- The previous container's logs could not be retrieved. The earlier crashes are inferred from the same exit code and BackOff events, not from their logs.
- Not an OOM: the memory limit is 64Mi and the batch uses about 400 KB. The exit code is 1, not 137.
- Timing: the pod was created at 11:02:43, and the first BackOff was at 11:07:13. That is a few minutes earlier than the "~11:05" you gave.

**Affected**
- `checkout-worker-0` (`BackOff`, exit code 1 `Error`, restartCount 3). The only pod in the StatefulSet.

**Checked, healthy**
- `payments-api-0` (`shop`): Running, 0 restarts, listed as a ready endpoint at <ip>.

**Fix**
1. Correct the hostname in the ConfigMap:
   ```
   kubectl patch configmap checkout-config -n shop --type merge -p '{"data":{"PAYMENTS_ENDPOINT":"http://payments-api.shop.svc:8080"}}'
   ```
   The worker re-reads its config every cycle, so it may recover without a restart. If it is still crash-looping after the kubelet syncs the mounted files, restart it with `kubectl delete pod checkout-worker-0 -n shop`. The StatefulSet will recreate it.
2. Confirm the dependency is healthy from inside the namespace, for example `curl http://payments-api.shop.svc:8080/healthz`. I did not run this check.
3. Check `PAYMENT_API_URL` (`https://payments.shop.example/v2`). The worker only checks that this key exists and never calls it, so it is not what caused the crash. Confirm it is the intended value.
4. Optional hardening: the worker exits after three failed dependency checks, so any dependency outage turns into a crash loop. Consider making the worker retry without exiting, or adding a readiness probe, so that the failure shows up as "not ready" rather than restarts.

