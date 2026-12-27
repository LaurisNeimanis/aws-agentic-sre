"""Shared helpers for the host-side tests: render Kustomize directories to JSON documents without a cluster.

Needs `kubectl` (its built-in Kustomize) and `yq` v4 on the PATH."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GITOPS = ROOT / "gitops"
PARTS = ("namespaces", "holmes", "shop", "monitoring")


def part_path(part):
    return GITOPS / ("holmes/manifests" if part == "holmes" else part)


def run(*args, stdin=None):
    return subprocess.run(args, check=True, capture_output=True, text=True, input=stdin).stdout


def documents(text):
    decoder, index, docs = json.JSONDecoder(), 0, []
    while index < len(text):
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text):
            break
        doc, index = decoder.raw_decode(text, index)
        if doc:
            docs.append(doc)
    return docs


def yaml_documents(text):
    return documents(run("yq", "-o=json", "-I=0", ".", "-", stdin=text))


def build(path):
    """The rendered objects of one Kustomize directory."""
    return yaml_documents(run("kubectl", "kustomize", str(path)))


def load_yaml(path):
    return documents(run("yq", "-o=json", "-I=0", ".", str(path)))


def pod_spec(doc):
    spec = doc.get("spec", {})
    if doc["kind"] == "CronJob":
        spec = spec["jobTemplate"]["spec"]
    return (spec.get("template") or {}).get("spec") if doc["kind"] != "Pod" else spec


def containers(doc):
    pod = pod_spec(doc) or {}
    return [c for field in ("initContainers", "containers") for c in pod.get(field, [])]
