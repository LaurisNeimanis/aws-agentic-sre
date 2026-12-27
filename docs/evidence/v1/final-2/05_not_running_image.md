# 05_not_running_image · final-2

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T11:51:27Z, 27.0 s, 5 model calls. Tools: fetch_pod_logs x1, kubernetes_jq_query x6, kubernetes_tabular_query x3.

## Question

The checkout worker in the shop namespace has not been running since around 11:50 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The image tag python:3.15.9-alpine3.24 does not exist, so the image cannot be pulled
- Proposes restoring the previous tag or digest

## Answer

**Why the checkout worker is down:** the StatefulSet was updated to a Python image tag that the registry cannot find, so the new pod can't start.

**Confirmed from cluster data**
- ArgoCD (`argocd-controller`) applied a new revision to StatefulSet `shop/checkout-worker` at 11:50:47Z (generation 18). The old pod `checkout-worker-0` was deleted by the StatefulSet controller at the same moment (`SuccessfulDelete`, `Killing`). This was a rollout.
- The new pod `checkout-worker-0` was created at 11:51:19Z and is stuck in `Pending` / `ImagePullBackOff`.
- The image is `docker.io/library/python:3.15.9-alpine3.24`. The kubelet reports: `Failed to pull image ... code = NotFound desc = ... docker.io/library/python:3.15.9-alpine3.24: not found`.
- Because the pod never started, there are no application logs for it. The log fetch returned `container "worker" is waiting to start`.
- The StatefulSet has `replicas: 1`, so there is no running worker while this image is missing.

**Likely cause**
- The tag `3.15.9-alpine3.24` most likely does not exist on Docker Hub, either as a typo or as a version that was never published. I could not query Docker Hub directly, so this is a hypothesis until the tag is checked.

**Affected**
- `shop/checkout-worker-0`: `ImagePullBackOff` (`Failed`, `BackOff` events). Its owner is StatefulSet `checkout-worker`, which has `availableReplicas: 0`.

**Checked, healthy**
- `shop/payments-api-0`: Running and Ready, using `docker.io/library/python:3.15.2-alpine3.24@sha256:0f9552...`. It is pinned by digest and is a known-good base image in the same namespace.

**Not checked**
- The previous checkout-worker image. ControllerRevisions are Forbidden for this service account, and the ArgoCD Application CRD is not present on this cluster, so I could not see the Git revision that was synced. I can't confirm the old image was `3.15.2`.

**Fix**
1. In the Git repo that ArgoCD syncs for `shop` (tracking ID `ai-portfolio-shop:apps/StatefulSet:shop/checkout-worker`), change the image to a tag that exists. The known-good choice is `docker.io/library/python:3.15.2-alpine3.24`, the same base that `payments-api` runs. Pin it by digest as well.
2. Before merging, confirm the tag exists, for example with `docker manifest inspect docker.io/library/python:<tag>`, or on the Docker Hub tags page.
3. Don't use `kubectl set image` as the fix. ArgoCD will revert it if self-heal is on. If you need an immediate workaround, pause auto-sync for this app first.
4. Once synced, the StatefulSet controller will recreate `checkout-worker-0`. Watch for `Pulled` and `Started` events and check the worker logs for runtime errors.
5. To prevent a repeat, add an image-existence check to CI for manifests that change image tags.

