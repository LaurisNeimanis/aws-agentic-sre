# 01_restart_config_key · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T09:45:52Z, 27.6 s, 6 model calls. Tools: bash x4, fetch_pod_logs x2, kubernetes_jq_query x1, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 09:42 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The worker exits because the setting PAYMENT_API_URL is missing: its key in ConfigMap checkout-config was renamed to PAYMENT_API_ENDPOINT
- Proposes restoring the key through Git

## Answer

**Root cause:** `checkout-worker-0` exits on startup because the worker requires a config key that the ConfigMap doesn't contain.

**Evidence**
- Worker logs (4 lines, 09:45:55Z, the current run): `configuration key PAYMENT_API_URL missing`, then exit code 1. The previous run also ended with exit code 1 (`Reason: Error`).
- `worker.py` (in ConfigMap `checkout-code-5mdb7dkbgb`) sets `REQUIRED = "PAYMENT_API_URL"`. If that file is missing from `/etc/checkout`, it logs the error and calls `sys.exit(1)`.
- ConfigMap `checkout-config` (mounted at `/etc/checkout`) has `PAYMENT_API_ENDPOINT` and `PAYMENTS_ENDPOINT`, but no `PAYMENT_API_URL`.
- Kubelet events: `BackOff` ("Back-off restarting failed container worker"), restart count 4. The pod is `Running` on `<node>` but not Ready.
- The ConfigMap and StatefulSet were both created at 08:44:30Z and the ConfigMap hasn't changed since. The pod was first created at 09:39:43Z. The name mismatch was therefore likely present from the start. I could not confirm this from Git history.

**Fix**
1. Make the key match in Git, the source of truth. `checkout-config` carries an ArgoCD tracking annotation (`ai-portfolio-shop`), so a direct `kubectl patch` may be reverted on the next sync. Add `PAYMENT_API_URL` to the ConfigMap in the repo (or rename `PAYMENT_API_ENDPOINT`), then sync.
   - The worker only checks that `PAYMENT_API_URL` is non-empty. It never uses its value.
   - Confirm the intended value. `PAYMENT_API_ENDPOINT` is `https://payments.shop.example/v2`, while `PAYMENTS_ENDPOINT` (the one the worker actually health-checks) is `http://payments-api.shop.svc:8080`. The two keys point at different hosts.
2. Alternative: change `REQUIRED` in `worker.py` to `PAYMENT_API_ENDPOINT`. This needs a new code ConfigMap (the name is hash-suffixed) and a StatefulSet rollout, so it's more invasive.
3. After the fix, the worker should get past the config check. It will then probe `http://payments-api.shop.svc:8080/healthz` every 10s and exit after 3 consecutive failures. I did not check whether `payments-api` is healthy, so that is a possible next failure.

**Not verified**
- `kubectl rollout history` was blocked because it needs approval in this session, so I could not check the StatefulSet revision history (generation 7) for what changed.
- I did not check other workloads in `shop`.

