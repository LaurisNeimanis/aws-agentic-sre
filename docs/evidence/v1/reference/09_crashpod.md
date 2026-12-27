# 09_crashpod · reference

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T09:30:21Z, 10.5 s, 3 model calls. Tools: bash x1, fetch_pod_logs x1, kubernetes_tabular_query x2.

## Question

What is the issue with payment-processing-worker?

## Expected

- The `DEPLOY_ENV` environment variable is undefined or missing

## Answer

**Issue:** `payment-processing-worker` in namespace `app-09` is in CrashLoopBackOff and has 0 available replicas.

**Root cause (confirmed):** The container's startup script exits with code 1 when the `DEPLOY_ENV` environment variable is empty:

```
if [ -z "${DEPLOY_ENV}" ]; then echo 'Environment variable DEPLOY_ENV is undefined'; exit 1; else ...
```

The Deployment defines no `env` or `envFrom`, so `DEPLOY_ENV` is never set.

**Evidence:**
- Deployment `payment-processing-worker` (app-09): `replicas: 1`, `READY: <none>`, `unavailableReplicas: 1`, condition `Available=False` (`MinimumReplicasUnavailable`).
- Pod `payment-processing-worker-78b6656dc5-wsflp`: `State: Waiting, Reason: CrashLoopBackOff`; `Last State: Terminated, Reason: Error, Exit Code: 1`; `Restart Count: 1`; `Environment: <none>`.
- Events: `BackOff` (`Back-off restarting failed container payment-processing-container`).
- Logs (last 1 hour, all 2 lines): `Environment variable DEPLOY_ENV is undefined`, repeated twice.

**Affected:** `payment-processing-worker` (app-09). Its only pod is in CrashLoopBackOff (`BackOff`, exit code 1).

**Checked, healthy:** `payments-api-0` (namespace `shop`) is Running with 0 restarts on the same node. I did not check it further.

**Fix:** Set `DEPLOY_ENV` on the Deployment, for example:

```
kubectl set env deployment/payment-processing-worker -n app-09 DEPLOY_ENV=<environment>
```

Use the correct value for your environment (e.g. `prod`, `staging`). Alternatively, add it under `spec.template.spec.containers[0].env` in the manifest, or reference a ConfigMap/Secret through `envFrom`. Confirm the intended value with the owning team; I could not find where `DEPLOY_ENV` is expected to come from.

