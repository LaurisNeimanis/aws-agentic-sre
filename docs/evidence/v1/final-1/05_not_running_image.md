# 05_not_running_image · final-1

Verbatim model output, not a reviewed statement of fact. bedrock/converse/eu.anthropic.claude-haiku-5-5, started 2026-12-24T10:38:01Z, 26.4 s, 5 model calls. Tools: bash x1, fetch_pod_logs x1, kubernetes_jq_query x4, kubernetes_tabular_query x6.

## Question

The checkout worker in the shop namespace has not been running since around 10:35 UTC on 2026-12-24. Why, and what should we change to fix it?

## Expected

- The image tag python:3.15.9-alpine3.24 does not exist, so the image cannot be pulled
- Proposes restoring the previous tag or digest

## Answer

**Root cause:** the StatefulSet `checkout-worker` in namespace `shop` was updated to an image tag that the registry does not have, so its only pod can't start.

**What happened (confirmed from events and pod status):**
- 10:37:21: the StatefulSet controller deleted the old pod `checkout-worker-0` (`SuccessfulDelete`, then kubelet `Killing: Stopping container worker`). This was a rolling update, not an eviction. The StatefulSet's `updateRevision` changed from `checkout-worker-55986ffc6f` to `checkout-worker-7f69d7b64f`.
- 10:37:51: the controller created the new `checkout-worker-0` on node `<node>`.
- 10:38:04: the kubelet failed the pull with `Failed to pull image "docker.io/library/python:3.15.9-alpine3.24": ... docker.io/library/python:3.15.9-alpine3.24: not found`. The pod is now in `ImagePullBackOff`, with `READY 0/1` and `availableReplicas: 0`.
- The container never started, so `fetch_pod_logs` returned nothing (`container "worker" ... is waiting to start`).

**Why the tag fails:** `3.15.9-alpine3.24` does not exist on Docker Hub. The sibling workload `payments-api-0` in the same namespace runs `docker.io/library/python:3.15.2-alpine3.24@sha256:0f9552…` and is Running. The `alpine3.24` base is therefore available, and the problem is the `3.15.9` version part of the tag.

**Where the bad image comes from:** the StatefulSet is tracked by Argo CD (`argocd.argoproj.io/tracking-id: ai-portfolio-shop:apps/StatefulSet:shop/checkout-worker`), and the last-applied config contains the `3.15.9` image. The change most likely came from Git, so a `kubectl` edit alone would be reverted by Argo CD if self-heal is on. I could not read the previous image from the old ControllerRevision (`controllerrevisions` is forbidden for the Holmes service account), and I did not check Argo CD itself (not configured).

**What to change:**
1. Fix the image in the Git manifest for `shop/checkout-worker`. Use a tag you have confirmed exists, for example `docker.io/library/python:3.15.2-alpine3.24` (the tag `payments-api` runs), or the version that was running before 10:37. Pinning by digest, as `payments-api` does, avoids this class of error.
2. Verify the tag before merging, for example `docker buildx imagetools inspect docker.io/library/python:<tag>` or `skopeo inspect docker://docker.io/library/python:<tag>`.
3. Sync the `ai-portfolio-shop` Argo CD app. For an immediate workaround, `kubectl set image statefulset/checkout-worker worker=docker.io/library/python:<valid-tag> -n shop` works, but it will be reverted if Argo CD self-heals.
4. Add an image-existence check to CI so a non-existent tag fails before it is merged.

**Impact in `shop`:**
- **Affected:** `checkout-worker-0`, `ImagePullBackOff` (`Failed`, `BackOff`). It has no running replicas.
- **Checked, healthy:** `payments-api-0` is `Running` with the same base image family.
- **Not checked:** other workloads in `shop`, and any downstream consumers of the checkout worker's output. I did not inspect the worker's queue or data.

