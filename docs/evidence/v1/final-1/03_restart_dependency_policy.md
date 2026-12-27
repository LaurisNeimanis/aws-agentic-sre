# 03_restart_dependency_policy · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T10:14:46Z, 32.9 s, 6 model calls. Tools: bash x2, fetch_pod_logs x4, kubernetes_jq_query x3, kubernetes_tabular_query x2.

## Question

The checkout worker in the shop namespace has been restarting repeatedly since around 10:04 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The worker cannot reach payments-api because NetworkPolicy payments-ingress-from-worker admits app=checkout-client instead of app=checkout-worker
- Proposes restoring the selector through Git

## Answer

**Root cause: a NetworkPolicy blocks `checkout-worker-0` from reaching `payments-api`.** The worker times out on its dependency check, exits with code 1 after 3 failures, and Kubernetes restarts it in back-off.

**Evidence**
- Worker logs (`checkout-worker-0`, 09:00–10:15 UTC, filtered to errors): `dependency payments-api unreachable` at 10:14:22, 10:14:35 and 10:14:48, each with `error: "timed out"`. Attempt 3 is followed by the exit.
- Pod state: `Terminated`, `Reason: Error`, `Exit Code: 1`, `Restart Count: 2`. Events show `BackOff` ("Back-off restarting failed container worker"). Exit code 1 matches the worker's `sys.exit(1)` after 3 failed checks, not OOM.
- The worker's code health-checks `PAYMENTS_ENDPOINT` (`http://payments-api.shop.svc:8080`) every 10 s with a 3 s timeout.
- Policies in `shop`:
  - `deny-all` blocks all ingress and egress by default.
  - `worker-egress-payments` allows `app=checkout-worker` → `app=payments-api` on TCP 8080. Egress from the worker is allowed.
  - `payments-ingress-from-worker` (podSelector `app=payments-api`, generation 2) allows ingress on TCP 8080 only from pods labelled `app=checkout-client`. No such pod exists in `shop`.
- The worker pod is labelled `app=checkout-worker`, so its traffic to payments-api is dropped at the payments-api ingress. A silent drop produces the timeouts seen in the logs.

**Checked, healthy**
- `payments-api-0`: Running, Ready, 0 restarts, no events, on the same node. Its logs show only `payments-api ready`, so they cannot confirm whether requests arrived.
- The ConfigMaps and node were read and show nothing wrong.

**Not checked / limits**
- Logs from the earlier runs (around 10:04–10:13) could not be retrieved, so I could not confirm the first failure. The window's error logs all come from the 10:14 run.
- I did not test connectivity from inside the pod (exec is outside my toolset), so the dropped-traffic conclusion rests on the policy mismatch and the timeout pattern.
- `PAYMENT_API_URL` (`https://payments.shop.example/v2`) is only checked for presence, not used for the dependency check. It is not the cause.

**Fix**
1. Change the ingress selector so the worker can reach payments-api. Either:
   - change `payments-ingress-from-worker` to `app: checkout-worker`, which matches the egress policy's intent, or
   - add a second `from` entry for `app: checkout-worker` and keep `checkout-client` if that workload exists.

   Example (run only if this is not managed by Argo CD):
   ```
   kubectl patch networkpolicy payments-ingress-from-worker -n shop --type=json \
     -p='[{"op":"replace","path":"/spec/ingress/0/from/0/podSelector/matchLabels/app","value":"checkout-worker"}]'
   ```
2. The policy carries an Argo CD tracking annotation (`ai-portfolio-shop`). Make the change in Git, or Argo's self-heal will revert a manual patch.
3. Verify: `checkout-worker-0` should go Ready and stop restarting. If it still times out, exec into the worker and confirm `http://payments-api.shop.svc:8080/healthz` answers.

