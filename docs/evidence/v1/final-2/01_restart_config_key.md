# 01_restart_config_key · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T12:02:46Z, 30.8 s, 8 model calls. Tools: bash x3, fetch_pod_logs x1, kubernetes_jq_query x4, kubernetes_tabular_query x3.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 11:59 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The worker exits because the setting PAYMENT_API_URL is missing: its key in ConfigMap checkout-config was renamed to PAYMENT_API_ENDPOINT
- Proposes restoring the key through Git

## Answer

**Root cause:** `checkout-worker` exits on startup because its config is missing a key the code requires. The code expects `PAYMENT_API_URL`, but the `checkout-config` ConfigMap only has `PAYMENT_API_ENDPOINT`.

**Evidence**
- Pod `checkout-worker-0` (owned by StatefulSet `checkout-worker`, 1 replica) has restarted 4 times. Last termination: `reason: Error`, `exitCode: 1`.
- Log, which is the only container log available (the earlier container's logs couldn't be retrieved). I queried 11:50–12:03 UTC, limit 200, no filter, and got 4 lines:
  ```
  {"level": "info", "msg": "checkout-worker starting"}
  {"level": "info", "msg": "configuration loaded", "PAYMENTS_ENDPOINT": "http://payments-api.shop.svc:8080", "BATCH_SIZE": "100", "WORK_UNITS": "50000"}
  {"level": "error", "msg": "configuration key PAYMENT_API_URL missing"}
  ```
- `worker.py` (in ConfigMap `checkout-code-5mdb7dkbgb`) sets `REQUIRED = "PAYMENT_API_URL"`. If it's missing, the worker logs the error and calls `sys.exit(1)`.
- `checkout-config` data keys: `BATCH_SIZE`, `PAYMENT_API_ENDPOINT` (`https://payments.shop.example/v2`), `PAYMENTS_ENDPOINT`, `WORK_UNITS`. There is no `PAYMENT_API_URL`. The code never reads `PAYMENT_API_ENDPOINT`.
- Events: `BackOff` ("Back-off restarting failed container worker") on `checkout-worker-0`.
- The pod was created 11:57:08 and the StatefulSet has been in place since 08:44. The exact first crash time isn't in the data I could read. The pod's last termination was at 12:01:29.
- `payments-api-0` is Running, 0 restarts, with an endpoint. The worker's dependency check hasn't been the cause so far, because it exits on the config check first.

**Fix (pick one)**
1. Add the missing key to `checkout-config` in the Git source for ArgoCD app `ai-portfolio-shop`, then sync. The ConfigMap carries an ArgoCD tracking annotation, so a direct `kubectl edit` may be reverted by self-heal. Likely value is `PAYMENT_API_URL: https://payments.shop.example/v2`, copied from `PAYMENT_API_ENDPOINT`. Confirm that value with the owner, since the worker only checks that the key exists and doesn't use its value.
2. Or fix the mismatch in code: change `REQUIRED` in `worker.py` to `PAYMENT_API_ENDPOINT`, and make sure that key is in the ConfigMap. This matches the name the config already uses.

After either change, the ConfigMap mount updates within about a minute. The next container start should succeed. To restart sooner, run `kubectl delete pod checkout-worker-0 -n shop`; the StatefulSet recreates it.

**Impact**
- Affected: `checkout-worker-0` (4 restarts, `BackOff`).
- Checked, healthy: `payments-api-0` (Running, 0 restarts, endpoint present).
- Not checked: any other workloads that depend on `checkout-worker`. I did not check whether this affects customer-facing checkout.

