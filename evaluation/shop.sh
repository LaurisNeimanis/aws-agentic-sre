#!/usr/bin/env bash
# Fault injection and recovery of the evaluation cases. A fault is one Git commit on the shop branch that Argo CD
# follows (scripts/incident.py); recovery is its revert.
#
#   shop.sh reset                   new server Pod, no events left in `shop`, a quiet gap; needs the port-forward loop
#   shop.sh inject <transition>     commit, check and push the fault once the alarms are quiet, wait for the sync
#   shop.sh wait <symptom>          wait until the workload shows it: restarting, slow, image-pull, pending, unready, healthy
#   shop.sh recover                 revert the fault, wait for the sync, replace the worker Pod
#
# Environment: SHOP_TREE (a checkout of the shop branch that can push), RELEASE (the deployed commit), and kubectl and
# AWS credentials for the cluster.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${SHOP_TREE:?}" "${RELEASE:?}"

# wait_for <seconds> <description> <command...>: bounded polling.
wait_for() {
  local end=$(( $(date +%s) + $1 )) what=$2
  shift 2
  until "$@"; do
    [ "$(date +%s)" -lt "$end" ] || { echo "timed out waiting for $what"; return 1; }
    sleep 10
  done
  echo "$(date -u +%FT%TZ) $what"
}

alarm() {
  aws cloudwatch describe-alarms --region eu-north-1 --alarm-names "aws-agentic-sre-checkout-worker-$1" \
    --query 'MetricAlarms[0].StateValue' --output text
}
quiet() { [ "$(alarm restarts)" != ALARM ] && { [ "$(alarm cpu)" != ALARM ]; }; }
worker() { kubectl -n shop get pod checkout-worker-0 -o "jsonpath=$1" 2>/dev/null; }
synced() { [ "$(kubectl -n argocd get application aws-agentic-sre-shop -o 'jsonpath={.status.sync.revision} {.status.sync.status}')" = "$1 Synced" ]; }
publish() {
  python3 -I "$REPO/scripts/incident.py" verify --base "$RELEASE" --repo-root "$SHOP_TREE"
  git -C "$SHOP_TREE" push -q origin HEAD
  kubectl -n argocd annotate application aws-agentic-sre-shop argocd.argoproj.io/refresh=normal --overwrite >/dev/null
  wait_for 300 "Argo CD synced" synced "$(git -C "$SHOP_TREE" rev-parse HEAD)"
}

is_restarting() { [ "$(worker '{.status.containerStatuses[0].restartCount}')" -ge 2 ] 2>/dev/null && [ "$(alarm restarts)" = ALARM ]; }
is_slow() { [ "$(alarm cpu)" = ALARM ] && kubectl -n shop logs checkout-worker-0 --since=10m | grep -q "slow batch"; }
is_image_pull() { [[ "$(worker '{.status.containerStatuses[0].state.waiting.reason}')" =~ ^(ErrImagePull|ImagePullBackOff)$ ]]; }
is_pending() { [ "$(worker '{.status.phase}')" = Pending ]; }
is_unready() { [ "$(worker '{.status.phase}/{.status.containerStatuses[0].ready}')" = Running/false ]; }
is_healthy() { [ "$(worker '{.status.containerStatuses[0].ready}')" = true ]; }

case "${1:-}" in
  reset)
    kubectl -n ai-agent delete pod -l app=holmes --wait=true
    kubectl -n ai-agent rollout status deploy/holmes-holmes --timeout=300s
    kubectl -n shop delete events --all
    sleep "${GAP:-150}"  # keeps Bedrock's one-minute metrics attributable to one case
    wait_for 120 "server reachable" curl -s -o /dev/null http://127.0.0.1:8080/healthz
    ;;
  inject)
    git -C "$SHOP_TREE" diff --quiet "$RELEASE" -- gitops/shop || { echo "the shop branch still carries a fault"; exit 1; }
    wait_for 900 "both alarms quiet" quiet
    python3 -I "$REPO/scripts/incident.py" "$2" --repo-root "$SHOP_TREE" >/dev/null
    git -C "$SHOP_TREE" add -A gitops/shop
    kubectl kustomize "$SHOP_TREE/gitops/shop" >/dev/null
    # A neutral message: the investigator may see it through the cluster's logs.
    git -C "$SHOP_TREE" commit -qm "shop: update settings"
    publish
    echo "since=$(date -u +%FT%TZ)"  # the time the question names
    ;;
  wait)
    wait_for 600 "${2}" "is_${2//-/_}"
    ;;
  recover)
    if ! git -C "$SHOP_TREE" diff --quiet "$RELEASE" -- gitops/shop; then
      git -C "$SHOP_TREE" revert --no-edit HEAD >/dev/null
      publish
    fi
    kubectl -n shop delete pod checkout-worker-0 --wait=true >/dev/null
    kubectl -n shop wait --for=condition=Ready pod/checkout-worker-0 --timeout=180s
    ;;
  *)
    echo "usage: shop.sh reset | inject <transition> | wait <symptom> | recover"; exit 2
    ;;
esac
