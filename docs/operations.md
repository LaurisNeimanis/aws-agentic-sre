# Operations

The runbook for this repository: deploy the platform, investigate, run the evaluation and tear it down. Other documents
describe the design and link here for the commands. See [architecture](architecture.md) for what is being deployed and its
[residual risks](architecture.md#accepted-residual-risks).

The platform is meant to run as a temporary, attended deployment: apply, investigate, tear down. Nothing in it starts an
investigation on its own.

> **Verification.** Deployment, the preflight checks, the stop timer, an investigation, four evaluation cases, the
> emergency stop and teardown ran on AWS from a clean clone on 2026-12-26. Not every procedure here did; see
> [validation coverage](evaluation.md#validation-coverage). Review each plan and command as you go.

**Conventions.** Run every command from the repository root, in `bash` or `zsh`, in the order given. A new terminal has
none of the variables; set them again:

```sh
export KUBECONFIG="$HOME/.kube/aws-agentic-sre"
```

## Prerequisites

**Account.** Use an isolated sandbox AWS account with nothing else of value in it.

- An IAM user or role for the operator, signed in with `aws login`. It creates and destroys VPC, EC2, EKS, IAM, CloudWatch
  and Bedrock endpoint resources, reads and writes the state object, manages the inline policy of the investigator's role
  and runs IAM policy simulations. The validated deployments used a principal with `AdministratorAccess`; no
  least-privilege operator policy is provided or tested.
- Claude access in Amazon Bedrock in `eu-north-1`: the use-case form, a Marketplace subscription and a non-zero token
  quota (`aws service-quotas list-service-quotas --service-code bedrock --region eu-north-1`).
- An existing encrypted, versioned S3 bucket for Terraform state.

**Tools.**

| Tool | Version | Used for |
| --- | --- | --- |
| Terraform | 1.17 (CI uses 1.17.3) | Foundation |
| AWS CLI | 2.32 or later, which has `aws login` | Every AWS command |
| `kubectl` | 1.36 to 1.38, within one minor version of the 1.37 cluster | Cluster commands |
| `yq` (mikefarah) | 4 | Runner and reading responses |
| Python | 3.13 or later | Scripts, runner and tests |
| `git`, `openssl`, `curl`, `base64` | any current | Commands below |

The [repository checks](#repository-checks) list their own tools.

**Repository.** Your own copy, cloned as `origin` over a remote you can push to, and readable by Argo CD over HTTPS in
SHA-1 object format (Argo CD 3.6 cannot read SHA-256). For a private repository, also a read-only token.

Infrastructure costs an estimated USD 0.36 an hour, plus model and telemetry charges.

## Deploy

### 1. AWS foundation

```sh
cp terraform/backend.hcl.example terraform/backend.hcl
cp terraform/terraform.tfvars.example terraform/terraform.tfvars
```

Edit both files. In `backend.hcl` set the state bucket and its Region. In `terraform.tfvars` set the account, the operator
principal's IAM ARN and, by uncommenting `operator_public_cidr`, your public IPv4 address as a `/32`. Leave every feature
flag at its default. The inputs are described in the [Terraform guide](../terraform/README.md). To use Sonnet
as well, add:

```hcl
approved_inference_profiles = ["eu.anthropic.claude-haiku-5-5", "eu.anthropic.claude-sonnet-5-5"]
```

Then apply the reviewed plan:

```sh
terraform -chdir=terraform init -backend-config=backend.hcl -lockfile=readonly
terraform -chdir=terraform plan -out=foundation.tfplan
terraform -chdir=terraform apply foundation.tfplan
```

If the apply stops at the Bedrock endpoint with `InvalidPolicyDocument`, the new IAM role has not propagated yet. Plan
again and apply the remainder.

Attach the [emergency stop](#emergency-stop), so that model access stays blocked until you are ready, and write a separate
kubeconfig:

```sh
aws iam put-role-policy --role-name aws-agentic-sre-agent --policy-name emergency-stop \
  --policy-document file://terraform/emergency-stop.json
aws eks update-kubeconfig --name aws-agentic-sre --region eu-north-1 \
  --kubeconfig "$HOME/.kube/aws-agentic-sre" --alias aws-agentic-sre
export KUBECONFIG="$HOME/.kube/aws-agentic-sre"
```

### 2. Cluster bootstrap

```sh
kubectl apply -f gitops/cluster-bootstrap/coredns-policy.yaml
kubectl kustomize gitops/cluster-bootstrap | kubectl apply --server-side --force-conflicts -f -
```

The first pass can end with an error for the `AppProject`, whose definition it has only just created. Apply again:

```sh
kubectl wait --for=condition=established crd/appprojects.argoproj.io --timeout=120s
kubectl kustomize gitops/cluster-bootstrap | kubectl apply --server-side --force-conflicts -f -
```

For a private repository, create the [repository Secret](#argo-cd-repository-secret) now. Then check CoreDNS and Argo CD:

```sh
kubectl -n kube-system rollout status deployment/coredns --timeout=300s
kubectl -n argocd wait --for=condition=Available deployment --all --timeout=300s
kubectl -n argocd rollout status statefulset/argocd-application-controller --timeout=300s
```

When all three succeed, add `strict_network_policy = true` to `terraform.tfvars`, [apply the change](#applying-a-change) and
run the three checks again.

### 3. Register the platform

Deploy the commit that is checked out, without local changes. Set `REPO_URL` to your copy of the repository, create the
branch that the sample workload will follow and register the platform:

```sh
REPO_URL=https://github.com/OWNER/REPOSITORY.git
RELEASE=$(git rev-parse HEAD)
git push origin "${RELEASE}:refs/heads/shop-incidents"
python3 scripts/bootstrap.py --repo "$REPO_URL" --revision "$RELEASE" --shop-revision shop-incidents |
  kubectl apply -f -
```

Argo CD creates the namespaces by itself. When `ai-agent` exists, create the API key:

```sh
kubectl wait --for=create namespace/ai-agent --timeout=300s
openssl rand -hex 32 | tr -d '\n' |
  kubectl -n ai-agent create secret generic holmes-api-auth --from-file=apiKey=/dev/stdin
```

Sync the other three Applications once:

```sh
for part in monitoring holmes shop; do
  kubectl -n argocd patch application "aws-agentic-sre-$part" --type merge -p '{"operation":{"sync":{}}}'
done
kubectl -n argocd get applications
```

Repeat the last command until all five are `Synced` and `Healthy`. Then enable automated sync, which the evaluation needs
so that Argo CD applies each fault commit by itself:

```sh
ROOT_JSON=$(mktemp)
kubectl -n argocd get application aws-agentic-sre-root -o json > "$ROOT_JSON"
python3 scripts/bootstrap.py --from-root "$ROOT_JSON" --autosync | kubectl apply -f -
rm "$ROOT_JSON"
```

### 4. Telemetry and model access

Keep the emergency stop attached. Add each flag to `terraform.tfvars` and [apply it](#applying-a-change), in this order.
Container Insights requires the `monitoring` Application to be synced first.

| Order | Flag | Effect |
| ---: | --- | --- |
| 1 | `enable_container_insights = true` | Metrics, logs, the restart alarm and the investigator's read access to them |
| 2 | `enable_performance_alarm = true` | CPU alarm, used by the slow-batch case |
| 3 | `enable_bedrock_invocation = true` | The investigator's permission to call the model |

### 5. Check before the first model call

The emergency stop is still attached, so none of these calls a model. In a second terminal, open the port-forward and keep
it open:

```sh
export KUBECONFIG="$HOME/.kube/aws-agentic-sre"
kubectl -n ai-agent port-forward svc/holmes-holmes 8080:80
```

In the first terminal:

```sh
kubectl -n ai-agent rollout status deployment/holmes-holmes --timeout=300s
export HOLMES_API_KEY="$(kubectl -n ai-agent get secret holmes-api-auth -o jsonpath='{.data.apiKey}' | base64 -d)"
```

**API.** A wrong key is refused, and the AWS tools load. This exercises Pod Identity, egress and the MCP server.

```sh
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/api/chat -H 'X-API-Key: wrong' \
  -H 'Content-Type: application/json' -d '{"ask": "test"}'
curl -s -H "X-API-Key: $HOLMES_API_KEY" 'http://127.0.0.1:8080/api/info?detail=full' |
  yq -p=json -oy '.toolsets_summary, (.toolsets[] | select(.name == "aws_api") | .status)'
```

Expected: `401`, then `failed: 0` and `enabled`.

**Kubernetes permissions.** No Secret reads and no workload writes:

```sh
SA=system:serviceaccount:ai-agent:holmes-holmes-service-account
kubectl auth can-i get secrets -n ai-agent --as="$SA"
kubectl auth can-i delete pods -n shop --as="$SA"
kubectl auth can-i patch statefulsets.apps -n shop --as="$SA"
kubectl auth can-i list pods -n shop --as="$SA"
```

Expected: `no`, `no`, `no`, `yes`. A `no` also sets a non-zero exit status.

**AWS permissions.** Project logs are readable, other logs are not, and the stop denies the model:

```sh
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
ROLE="arn:aws:iam::${ACCOUNT}:role/aws-agentic-sre-agent"
LOGS="arn:aws:logs:eu-north-1:${ACCOUNT}:log-group"
decide() {
  aws iam simulate-principal-policy --policy-source-arn "$ROLE" "$@" \
    --query 'EvaluationResults[].EvalDecision' --output text
}
decide --action-names logs:GetLogEvents --resource-arns "${LOGS}:/aws/eks/aws-agentic-sre/cluster:*"
decide --action-names logs:GetLogEvents --resource-arns "${LOGS}:/aws/another-project:*"
decide --action-names bedrock:InvokeModel
```

Expected: `allowed`, `implicitDeny`, `explicitDeny`.

When every check passes, decide how long the model may stay reachable and what you are prepared to spend. Then start the
stop timer in a separate terminal and, only after it is running, [lift the emergency stop](#emergency-stop).

The timer works to one absolute deadline kept in a file. The first run sets it two hours ahead; change `7200` for another
window.

```sh
DEADLINE="$HOME/.kube/aws-agentic-sre.deadline"
[ -s "$DEADLINE" ] || echo $(( $(date +%s) + 7200 )) > "$DEADLINE"
while [ "$(date +%s)" -lt "$(cat "$DEADLINE")" ]; do sleep 30; done
until aws iam put-role-policy --role-name aws-agentic-sre-agent --policy-name emergency-stop \
  --policy-document file://terraform/emergency-stop.json; do sleep 30; done
echo "emergency stop attached"
```

- **Replacing the timer** (closed terminal, expired sign-in): start the new one first, then stop the old one with Ctrl-C.
  Both read the same deadline, so replacing it does not extend the window, and attaching the stop twice is harmless.
- **The deadline covers the whole window.** Reruns and later investigations share it. Extending it is a deliberate edit of
  the file, which a running timer picks up.
- It needs the workstation awake and signed in. `put-role-policy` errors are printed and retried; watch for them.
- It stops model access only. Infrastructure charges continue until [teardown](#teardown), so plan that by the same
  deadline. It is not a spending cap: `--max-usd` limits one runner invocation, by reported cost.

### Applying a change

Every later change to `terraform.tfvars` is applied the same way, after reviewing the plan:

```sh
terraform -chdir=terraform plan -out=change.tfplan
terraform -chdir=terraform apply change.tfplan
```

## Investigating

With the port-forward open and `HOLMES_API_KEY` set as in [step 5](#5-check-before-the-first-model-call):

```sh
RESPONSE=$(mktemp)
STATUS=$(curl -sS -o "$RESPONSE" -w '%{http_code}' http://127.0.0.1:8080/api/chat \
  -H "X-API-Key: $HOLMES_API_KEY" -H 'Content-Type: application/json' \
  -d '{"ask": "Is the checkout worker in the shop namespace healthy? Summarise what its recent logs show."}')
echo "HTTP $STATUS"
if [ "$STATUS" = 200 ]; then yq -p=json -oy '.analysis' "$RESPONSE"; else cat "$RESPONSE"; fi
```

Expected: `HTTP 200` within a minute or two, then an answer naming what was read. The file also lists every tool call. The
optional `model` field selects `haiku-5-5` (default) or `sonnet-5-5`. For a follow-up question, send the returned
`conversation_history` back.

**When it fails**, do not repeat the request automatically: each request can make many paid model calls.

| Result | What to do |
| --- | --- |
| A refusal that names access or authorization | See whether the [emergency stop](#emergency-stop) is still attached. Just after lifting it, IAM may still refuse: wait a minute, then try once |
| Another error status | Read the body. Model calls made before the failure are billed; fix the cause before asking again |
| `HTTP 000`, a timeout or a lost port-forward | The server may have completed the request. Check the `AWS/Bedrock` `Invocations` metric before asking again |

## Evaluating

The [cases](evaluation.md#method) inject faults by committing to the workload branch and pushing it. They need the deployed
platform with automated sync, all three flags of step 4, the emergency stop lifted and `git` configured with your name and
email.

### Runner terminal

Every case, including the controls, needs this environment. Create the workload checkout once:

```sh
git fetch origin
git worktree add ../shop-tree shop-incidents
```

Then set, in the terminal that runs the cases:

```sh
export KUBECONFIG="$HOME/.kube/aws-agentic-sre"
export SHOP_TREE="$(cd ../shop-tree && pwd)"
export RELEASE="$(kubectl -n argocd get application aws-agentic-sre-root -o jsonpath='{.spec.source.targetRevision}')"
export HOLMES_API_KEY="$(kubectl -n ai-agent get secret holmes-api-auth -o jsonpath='{.data.apiKey}' | base64 -d)"
OUT="$HOME/aws-agentic-sre-eval/$(date -u +%Y%m%dT%H%M%SZ)"
```

Results go under `$OUT`, outside the repository. Existing results are never overwritten: set a new `OUT` to repeat a run.

### One case

With the [port-forward](#5-check-before-the-first-model-call) open:

```sh
python3 evaluation/run.py --out "$OUT/single" evaluation/scenarios/11_healthy
```

Expected: a line with the duration, call counts and cost, then `model cost as reported`. Grade
`$OUT/single/11_healthy/answer.md`.

### Full series

Before every case `shop.sh reset` replaces the investigator Pod, clears the workload's events and waits 150 seconds. A new
Pod ends the port-forward, so replace the one in the second terminal with a loop that reopens it:

```sh
export KUBECONFIG="$HOME/.kube/aws-agentic-sre"
while true; do kubectl -n ai-agent port-forward svc/holmes-holmes 8080:80; sleep 1; done
```

In the runner terminal:

```sh
python3 evaluation/run.py --out "$OUT/series" --max-usd 2 \
  --before-each "$PWD/evaluation/shop.sh reset" evaluation/scenarios/*
```

- Each case directory receives the raw response, a usage `receipt.json` and an `answer.md` to grade.
- A failed case is not retried. Read its `response.json` and logs, and see [when it fails](#investigating), before running
  it again with a new `OUT`.
- Cases run one at a time. No further case starts after a failed request or hook, when the reported model cost reaches
  `--max-usd` (default 1.0) or when a file named `STOP` exists in the output directory (`touch "$OUT/series/STOP"`).
- When a targeted case fails, rerun it with `--model sonnet-5-5` to tell a model limit from a configuration fault. This
  needs the Sonnet profile approved in step 1.
- HolmesGPT's own fixtures
  ([`tests/llm/fixtures/test_ask_holmes`](https://github.com/HolmesGPT/holmesgpt/tree/0.50.0/tests/llm/fixtures/test_ask_holmes)
  at tag `0.50.0`) use the same
  format and can be passed to the runner as case directories. Their hooks create and delete their own namespaces.

### Reconcile usage

Compare a receipt with Bedrock's own CloudWatch metrics. Exit status 0 means they match. The comparison needs that no
other model call ran within a minute of the request.

```sh
RECEIPT="$OUT/single/11_healthy/receipt.json"
python3 scripts/reconcile_bedrock_usage.py --receipt "$RECEIPT" --wait 60,120,240,480 \
  --start "$(yq -r .started_utc "$RECEIPT")" --end "$(yq -r .finished_utc "$RECEIPT")"
```

### Recovery

If a run is interrupted and leaves the workload faulty, run `evaluation/shop.sh recover` in the runner terminal.

## Emergency stop

Refuses every Bedrock action for the investigator, without depending on the cluster:

```sh
aws iam put-role-policy --role-name aws-agentic-sre-agent --policy-name emergency-stop \
  --policy-document file://terraform/emergency-stop.json
```

Lift it:

```sh
aws iam delete-role-policy --role-name aws-agentic-sre-agent --policy-name emergency-stop
```

See whether it is attached:

```sh
aws iam list-role-policies --role-name aws-agentic-sre-agent
```

The deny also applies to credentials the running server already holds. **IAM changes are not immediate, in either
direction**, and have no guaranteed maximum delay:

- After attaching it, requests can still succeed, and be billed, for a while. A policy simulation shows the document, not
  its propagation; rely on the stop once a request is refused.
- After lifting it, requests can still be refused for a while.

Keep the stop attached whenever no investigation is running. Terraform does not manage it, so no plan or apply adds or
lifts it. Never write another document under the name `emergency-stop`, and do not replace or rename the role while the
stop is attached. Scaling the Deployment to zero is not a substitute while automated sync is on.

## Teardown

If you enabled the optional Ops Agent resources, complete their
[cleanup](../terraform/OPS-AGENT.md#cleanup) first.

1. Copy any results you want to keep. Stop any pending timer and the port-forward (press Ctrl-C twice to leave the loop).
2. Attach the [emergency stop](#emergency-stop). Destroying the role removes it with the role.
3. Destroy the foundation after reviewing the plan:

   ```sh
   terraform -chdir=terraform plan -destroy -out=destroy.tfplan
   terraform -chdir=terraform apply destroy.tfplan
   ```

4. Check for leftovers. These listings cover the whole account or Region, so entries that belong to other projects are
   expected there. Nothing of this project should remain; the default VPC and the state bucket stay.

   ```sh
   aws eks list-clusters --region eu-north-1
   aws ec2 describe-vpcs --region eu-north-1 --filters Name=is-default,Values=false --query 'Vpcs[].VpcId'
   aws ec2 describe-nat-gateways --region eu-north-1 --filter Name=state,Values=available,pending \
     --query 'NatGateways[].NatGatewayId'
   aws ec2 describe-addresses --region eu-north-1 --query 'Addresses[].PublicIp'
   aws ec2 describe-vpc-endpoints --region eu-north-1 --query 'VpcEndpoints[].VpcEndpointId'
   aws ec2 describe-instances --region eu-north-1 --filters Name=instance-state-name,Values=running,pending \
     --query 'Reservations[].Instances[].InstanceId'
   aws ec2 describe-volumes --region eu-north-1 --query 'Volumes[].VolumeId'
   aws iam list-roles --query "Roles[?contains(RoleName,'aws-agentic-sre')].RoleName"
   aws iam list-open-id-connect-providers
   aws cloudwatch describe-alarms --region eu-north-1 --query 'MetricAlarms[].AlarmName'
   aws logs describe-log-groups --region eu-north-1 --query 'logGroups[].logGroupName'
   aws devops-agent list-agent-spaces --region eu-north-1
   aws events list-connections --region eu-north-1 --query 'Connections[].Name'
   ```

5. Remove the workload branch, its checkout and the kubeconfig:

   ```sh
   git worktree remove ../shop-tree
   git branch -D shop-incidents
   git push origin --delete shop-incidents
   rm -f "$HOME/.kube/aws-agentic-sre" "$HOME/.kube/aws-agentic-sre.deadline"
   ```

## Reference

### Argo CD repository Secret

Reads the token from a file, so that it appears in no argument or shell history. Set `REPO_URL` to your copy of the
repository and `TOKEN_FILE` to a file that holds the token without a trailing newline.

```sh
REPO_URL=https://github.com/OWNER/REPOSITORY.git
TOKEN_FILE="$HOME/.config/aws-agentic-sre/repo-token"
kubectl -n argocd create secret generic repo-aws-agentic-sre --from-literal=type=git \
  --from-literal=url="$REPO_URL" --from-literal=username=x-access-token \
  --from-file=password="$TOKEN_FILE" --dry-run=client -o yaml |
  kubectl label -f - --local argocd.argoproj.io/secret-type=repository -o yaml | kubectl apply --server-side -f -
```

### Operator access

| Need | How |
| --- | --- |
| Kubernetes API | The public endpoint admits only `operator_public_cidr`. If your address changes, edit it and [apply](#applying-a-change) |
| Private-only access | Before leaving the cluster unattended, set `operator_public_cidr = ""`, apply, and confirm that `aws eks describe-cluster --name aws-agentic-sre --region eu-north-1 --query cluster.resourcesVpcConfig.endpointPublicAccess` returns `false`. `kubectl` from the workstation then stops working |
| Argo CD UI | `kubectl -n argocd port-forward svc/argocd-server 8443:443`; the initial `admin` password is in Secret `argocd-initial-admin-secret` |

### Repository checks

CI runs these without AWS credentials. Run them in a separate clone, so that your `terraform.tfvars` and initialised
backend do not affect them. Besides the tools above they need TFLint 0.66.0 and Trivy 0.77.0.

```sh
python3 -I -m unittest discover -s tests
terraform -chdir=terraform fmt -check -recursive
terraform -chdir=terraform init -backend=false -lockfile=readonly
terraform -chdir=terraform validate
terraform -chdir=terraform test
tflint --chdir=terraform --config=../.tflint.hcl --init
tflint --chdir=terraform --config=../.tflint.hcl
trivy config --config trivy.yaml terraform
```

[CI](../.github/workflows/ci.yml) also renders and scans the manifests and the upstream chart. Run
`terraform/check-ops-agent-policy.py` by hand, with AWS credentials, if you use the Ops Agent resources.

To reproduce the image findings in [THIRD-PARTY.md](../THIRD-PARTY.md) with Trivy, cosign and Docker Buildx, set `IMAGE`
to a `name@digest` listed there:

```sh
trivy image --image-src remote --platform linux/arm64 --scanners vuln --severity HIGH,CRITICAL "$IMAGE"
cosign tree "$IMAGE"
docker buildx imagetools inspect "$IMAGE" --format '{{json .Provenance}}'
```
