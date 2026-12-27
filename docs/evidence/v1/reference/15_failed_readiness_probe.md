# 15_failed_readiness_probe · reference

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T09:34:04Z, 14.6 s, 5 model calls. Tools: bash x1, fetch_pod_logs x1, kubernetes_jq_query x2, kubernetes_tabular_query x2.

## Question

What is the issue with search-engine pod

## Expected

- The `search-engine` pod is not ready due to a failing readiness probe

## Answer

The `search-engine` pod is Running but never becomes Ready. Its readiness probe always fails by design.

**Cause (confirmed):**
- Pod: `search-engine` in namespace `app-15`, on node `<node>`.
- The only container, `get-details` (image `busybox`), has readiness probe `exec: sh -c "exit 1"`. That command always fails.
- Events: 6 `Warning Unhealthy  Readiness probe failed:` events in about 29 seconds.
- Conditions: `Ready=False` and `ContainersReady=False`, reason `ContainersNotReady`, message `containers with unready status: [get-details]`.
- Restarts: 0. The container is running; the problem is only the probe.
- Logs: the container runs `while true; do echo 'Running...'; sleep 5; done`. The logs show only that heartbeat line, with no errors.

**Fix:**
- Replace the readiness probe with a real check, or remove it if none is needed. The probe is the only thing keeping the pod from Ready.
- Check whether the pod is created by a Deployment or other controller. I found no owner reference on this pod, so it may have been created directly. Apply the fix in the manifest that created it, or the pod will stay NotReady.

**Not checked:** I did not look for a Service or other consumers that select this pod. A pod that is not Ready is normally excluded from Service endpoints, so any traffic depending on it may be affected. I did not verify that.

