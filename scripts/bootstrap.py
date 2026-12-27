"""Render the Argo bootstrap without contacting the source repository.

Every Application is pinned to one immutable commit (--revision), except the shop: its Application follows
--shop-revision, the incident branch. A Git change on that ref (the incident fault and its revert) then reaches the
cluster, and no other part of the platform moves with it. The shop's AppProject permits only the namespace `shop` and a
short list of namespaced kinds; `scripts/incident.py verify` checks that the branch changes only the fault files.

The root records every selection in its `aws-agentic-sre/selections` annotation. A transition (autosync after preflight) re-renders from the live root with --from-root and changes only what is named on the command line, so
no other selection is lost. Workload Applications stay manual until --autosync, which is set deliberately after
preflight."""

import argparse
import json
from pathlib import Path
import re
from urllib.parse import urlparse

ARGO_API = "argoproj.io/v1alpha1"
SERVER = "https://kubernetes.default.svc"
ROOT = "aws-agentic-sre-root"
PARTS = ("namespaces", "holmes", "shop", "monitoring")
SELECTIONS = "aws-agentic-sre/selections"
CHOICES = ("repo", "revision", "shop_revision", "autosync", "ops_agent_supplement")
SHA = re.compile(r"[0-9a-f]{40}")
REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")


def metadata(name):
    return {"name": name, "namespace": "argocd"}


def operation(op, path, value):
    return {"op": op, "path": path, "value": value}


def patch(kind, part, operations):
    return {
        "target": {"kind": kind, "name": f"aws-agentic-sre-{part}"},
        "patch": json.dumps(operations),
    }


def bootstrap(repo, revision, autosync=False, shop_revision=None, ops_agent_supplement=False):
    patches = []
    for part in PARTS:
        patches.append(patch("AppProject", part, [
            operation("replace", "/spec/sourceRepos/0", repo),
        ]))
        target = shop_revision or revision if part == "shop" else revision
        # HolmesGPT comes from the upstream chart repository (source 0); its values and network rules from this one.
        sources = ["/spec/sources/1", "/spec/sources/2"] if part == "holmes" else ["/spec/source"]
        operations = [operation("replace", f"{source}/{field}", value)
                      for source in sources for field, value in (("repoURL", repo), ("targetRevision", target))]
        if part == "shop" and ops_agent_supplement:
            operations.append(operation("replace", "/spec/source/path", "gitops/shop-supplement"))
        if part == "namespaces":
            operations.append(operation("add", "/spec/syncPolicy", {
                "automated": {"selfHeal": True},
            }))
        elif autosync:
            operations.append(operation("add", "/spec/syncPolicy/automated", {
                "prune": True, "selfHeal": True,
            }))
        patches.append(patch("Application", part, operations))

    destination = {"server": SERVER, "namespace": "argocd"}
    selections = {"repo": repo, "revision": revision, "shop_revision": shop_revision, "autosync": bool(autosync),
                  "ops_agent_supplement": bool(ops_agent_supplement)}
    return {
        "apiVersion": "v1", "kind": "List",
        "items": [
            {
                "apiVersion": ARGO_API, "kind": "AppProject", "metadata": metadata(ROOT),
                "spec": {
                    "sourceRepos": [repo], "destinations": [destination],
                    "clusterResourceWhitelist": [],
                    "namespaceResourceWhitelist": [
                        {"group": "argoproj.io", "kind": kind} for kind in ("Application", "AppProject")
                    ],
                },
            },
            {
                "apiVersion": ARGO_API, "kind": "Application",
                "metadata": {**metadata(ROOT), "annotations": {SELECTIONS: json.dumps(selections, sort_keys=True)}},
                "spec": {
                    "project": ROOT, "destination": destination,
                    "source": {
                        "repoURL": repo, "targetRevision": revision, "path": "gitops/apps",
                        "kustomize": {"patches": patches},
                    },
                    "syncPolicy": {"automated": {"prune": True, "selfHeal": True}},
                },
            },
        ],
    }


def selections_of(root):
    """The selections recorded in a rendered or live root Application (a List from this script, or the Application)."""
    items = root.get("items") if root.get("kind") == "List" else [root]
    for item in items:
        if item.get("kind") == "Application" and item.get("metadata", {}).get("name") == ROOT:
            annotation = (item["metadata"].get("annotations") or {}).get(SELECTIONS)
            if annotation:
                chosen = json.loads(annotation)
                if set(chosen) != set(CHOICES):
                    raise ValueError("the root records an unexpected set of selections")
                return chosen
    raise ValueError("no root Application with recorded selections")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from-root", type=Path, metavar="FILE",
                        help="Start from the selections of a saved root (kubectl -n argocd get application aws-agentic-sre-root -o json)")
    parser.add_argument("--repo", help="Approved HTTPS Git URL without inline credentials")
    parser.add_argument("--revision", help="Immutable release commit (40 hex digits)")
    parser.add_argument("--shop-revision", help="Incident branch that the shop Application follows")
    parser.add_argument("--autosync", action=argparse.BooleanOptionalAction, default=None,
                        help="Workload reconciliation: enable after preflight (default off)")
    parser.add_argument("--ops-agent-read-networkpolicies", action=argparse.BooleanOptionalAction, default=None,
                        help="Add the Role that grants the Ops Agent group the NetworkPolicy read")
    args = parser.parse_args(argv)
    chosen = dict.fromkeys(CHOICES)
    chosen.update(autosync=False, ops_agent_supplement=False)
    if args.from_root:
        chosen.update(selections_of(json.loads(args.from_root.read_text())))
    named = {"repo": args.repo, "revision": args.revision, "shop_revision": args.shop_revision, "autosync": args.autosync,
             "ops_agent_supplement": args.ops_agent_read_networkpolicies}
    chosen.update({k: v for k, v in named.items() if v is not None})
    for key, flag in (("repo", "--repo"), ("revision", "--revision"), ("shop_revision", "--shop-revision")):
        if not chosen[key]:
            parser.error(f"{flag} is required (or --from-root)")
    url = urlparse(chosen["repo"])
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        parser.error("--repo requires an HTTPS Git URL without inline credentials")
    if not SHA.fullmatch(chosen["revision"]):
        parser.error("--revision requires a full 40-digit commit SHA, so that a release is immutable")
    if not REF.fullmatch(chosen["shop_revision"]) or SHA.fullmatch(chosen["shop_revision"]):
        parser.error("--shop-revision requires the incident branch name, so that a fault commit and its revert reach the shop")
    try:
        manifest = bootstrap(**chosen)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
