"""Host-side render checks. Run: python3 -m unittest discover -s tests

For every part of the platform this renders the objects as Argo CD does and checks, without a cluster:

- every namespaced object stays in a namespace its AppProject permits and uses a kind the project whitelists;
- every image is pinned by digest and no Secret or Helm chart is rendered;
- every Pod in a project namespace meets the Pod Security `restricted` profile, including init containers and native sidecars;
- the HolmesGPT values pin the image, require the API key, carry no credential and meet the same profile;
- an incident transition changes only what its scenario names, under gitops/shop.
"""
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from kube import GITOPS, PARTS, ROOT, build, containers, load_yaml, part_path, pod_spec  # noqa: E402

import incident  # noqa: E402

PROJECT_NAMESPACES = ("ai-agent", "shop")
# The chart and its repository are not fetched here; CI renders it for the configuration scan.
CHART_SOURCE = "https://robusta-charts.storage.googleapis.com"
ALLOWED_VOLUMES = {"configMap", "csi", "downwardAPI", "emptyDir", "ephemeral", "persistentVolumeClaim", "projected", "secret"}
RENDERED = {part: build(part_path(part)) for part in PARTS}


def restricted_violations(doc):
    """Violations of the Pod Security `restricted` profile (v1.37) in one rendered workload, by container."""
    pod = pod_spec(doc)
    if not pod:
        return []
    found, pod_context = [], pod.get("securityContext") or {}
    for key in ("hostNetwork", "hostPID", "hostIPC"):
        if pod.get(key):
            found.append(key)
    for volume in pod.get("volumes", []):
        if not set(volume) - {"name"} <= ALLOWED_VOLUMES:
            found.append("volume " + volume["name"])
    for c in [c for field in ("initContainers", "containers") for c in pod.get(field, [])]:
        ctx, name = c.get("securityContext") or {}, c["name"]
        if ctx.get("privileged"):
            found.append(name + ": privileged")
        if ctx.get("allowPrivilegeEscalation") is not False:
            found.append(name + ": allowPrivilegeEscalation")
        if "ALL" not in (ctx.get("capabilities") or {}).get("drop", []):
            found.append(name + ": capabilities.drop ALL")
        if (ctx.get("capabilities") or {}).get("add", []) not in ([], ["NET_BIND_SERVICE"]):
            found.append(name + ": capabilities.add")
        if not (ctx.get("runAsNonRoot") or pod_context.get("runAsNonRoot")):
            found.append(name + ": runAsNonRoot")
        if ctx.get("runAsUser", pod_context.get("runAsUser", 1)) == 0:
            found.append(name + ": runAsUser 0")
        if (ctx.get("seccompProfile") or pod_context.get("seccompProfile") or {}).get("type") not in ("RuntimeDefault", "Localhost"):
            found.append(name + ": seccompProfile")
        if any(p.get("hostPort") for p in c.get("ports", [])):
            found.append(name + ": hostPort")
        # Project rule beyond the profile: a read-only root file system.
        if ctx.get("readOnlyRootFilesystem") is not True:
            found.append(name + ": readOnlyRootFilesystem")
    return found


class Render(unittest.TestCase):
    def test_every_part_stays_inside_its_project(self):
        for part in PARTS:
            definition = load_yaml(GITOPS / "apps" / (part + ".yaml"))
            project = next(d for d in definition if d["kind"] == "AppProject")
            application = next(d for d in definition if d["kind"] == "Application")
            if part == "holmes":
                chart, values, manifests = application["spec"]["sources"]
                self.assertEqual((chart["repoURL"], chart["chart"], chart["targetRevision"]), (CHART_SOURCE, "holmes", "0.50.0"))
                self.assertEqual((values["ref"], manifests["path"]), ("values", "gitops/holmes/manifests"))
                self.assertIn(CHART_SOURCE, project["spec"]["sourceRepos"])
            else:
                self.assertEqual(application["spec"]["source"]["path"], "gitops/" + part)
                self.assertNotIn("sources", application["spec"], part)
            namespaces = {d["namespace"] for d in project["spec"]["destinations"]}
            kinds = {(w["group"], w["kind"]) for w in project["spec"].get("namespaceResourceWhitelist", [])}
            cluster = {(w["group"], w["kind"]) for w in project["spec"].get("clusterResourceWhitelist", [])}
            for doc in RENDERED[part]:
                kind, meta = doc["kind"], doc["metadata"]
                group = doc["apiVersion"].split("/")[0] if "/" in doc["apiVersion"] else ""
                self.assertNotEqual(kind, "Secret", part)
                if kind == "Namespace":
                    self.assertIn(("", "Namespace"), cluster, (part, meta["name"]))
                    continue
                self.assertIn(meta.get("namespace"), namespaces, (part, kind, meta["name"]))
                self.assertIn((group, kind), kinds, (part, kind, meta["name"]))
                for c in containers(doc):
                    self.assertRegex(c["image"], r"@sha256:[0-9a-f]{64}$", (part, kind, meta["name"], c["image"]))

    def test_namespaces(self):
        names = {d["metadata"]["name"]: d["metadata"].get("labels", {}) for d in RENDERED["namespaces"]}
        self.assertEqual(set(names), {*PROJECT_NAMESPACES, "amazon-cloudwatch"})
        for name in PROJECT_NAMESPACES:
            self.assertEqual(names[name].get("pod-security.kubernetes.io/enforce"), "restricted", name)
        self.assertNotIn("pod-security.kubernetes.io/enforce", names["amazon-cloudwatch"])

    def test_every_workload_meets_the_restricted_profile(self):
        checked = 0
        for part in ("shop",):
            for doc in RENDERED[part]:
                if pod_spec(doc):
                    self.assertEqual(restricted_violations(doc), [], (part, doc["kind"], doc["metadata"]["name"]))
                    checked += len(containers(doc))
        self.assertGreaterEqual(checked, 2)

    def test_the_profile_check_detects_violations(self):
        pod = {"kind": "Pod", "spec": {"hostNetwork": True, "volumes": [{"name": "h", "hostPath": {"path": "/"}}],
                                       "containers": [{"name": "root", "image": "x"}],
                                       "initContainers": [{"name": "side", "image": "x", "securityContext": {
                                           "runAsNonRoot": True, "allowPrivilegeEscalation": False,
                                           "capabilities": {"drop": ["ALL"]}, "readOnlyRootFilesystem": True}}]}}
        found = restricted_violations(pod)
        for expected in ("hostNetwork", "volume h", "root: allowPrivilegeEscalation", "root: runAsNonRoot",
                         "root: seccompProfile", "side: seccompProfile"):
            self.assertIn(expected, found)

    def test_every_project_namespace_denies_traffic_by_default(self):
        for part in ("holmes", "shop", "monitoring"):
            policies = [d for d in RENDERED[part] if d["kind"] == "NetworkPolicy"]
            self.assertTrue([p for p in policies if p["spec"]["podSelector"] == {} and
                             sorted(p["spec"]["policyTypes"]) == ["Egress", "Ingress"] and not p["spec"].get("egress")
                             and not p["spec"].get("ingress")], part)

    def test_the_investigator_values(self):
        (values,) = load_yaml(GITOPS / "holmes" / "values.yaml")
        self.assertRegex(values["image"], r"@sha256:[0-9a-f]{64}$")
        self.assertEqual(values["apiAuth"], {"enabled": True, "existingSecret": "holmes-api-auth"})
        env = {e["name"]: e["value"] for e in values["additionalEnvVars"]}
        self.assertFalse({n for n in env if re.search(r"API_KEY|ACCESS_KEY|SECRET|PASSWORD|BEARER|(^|_)TOKEN$", n)}, env)
        # The chart adds readOnlyRootFilesystem itself; these complete the `restricted` profile.
        pod = {"kind": "Pod", "spec": {"securityContext": values["podSecurityContext"], "containers": [
            {"name": "holmes", "securityContext": {**values["containerSecurityContext"], "readOnlyRootFilesystem": True}}]}}
        self.assertEqual(restricted_violations(pod), [])

    def test_the_investigator_egress(self):
        policies = {d["metadata"]["name"]: d for d in RENDERED["holmes"]}
        rules = policies["holmes-egress"]["spec"]["egress"]
        self.assertEqual([(r["to"][0]["ipBlock"]["cidr"], r["ports"][0]["port"]) for r in rules],
                         [("169.254.170.23/32", 80), ("0.0.0.0/0", 443)])

    def test_statefulset_recovers_from_a_reverted_template(self):
        # Measured on Kubernetes 1.37: with the default OrderedReady policy a StatefulSet whose template moved to a Pod that never
        # becomes Ready does not replace that Pod when the template is reverted; with Parallel it does.
        (sts,) = [d for d in RENDERED["shop"] if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "checkout-worker"]
        self.assertEqual(sts["spec"]["podManagementPolicy"], "Parallel")
        self.assertEqual((sts["metadata"]["name"], sts["spec"]["replicas"]), ("checkout-worker", 1))

    def test_incident_transitions_change_only_the_config(self):
        (baseline,) = [d for d in RENDERED["shop"] if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "checkout-worker"]
        (limit,) = [c["resources"]["limits"]["memory"] for c in containers(baseline)]
        self.assertEqual(limit, "64Mi")
        names = {d["metadata"]["name"] for d in RENDERED["shop"] if d["kind"] == "ConfigMap"}
        self.assertIn("checkout-config", names)
        for transition, check in (
                ("config-key-missing", lambda c: self.assertEqual(set(c), {"PAYMENT_API_ENDPOINT", "BATCH_SIZE", "PAYMENTS_ENDPOINT", "WORK_UNITS"})),
                ("memory-limit", lambda c: self.assertGreater(int(c["BATCH_SIZE"]) * incident_record_bytes(), 64 * 1024 * 1024)),
                ("order-note", lambda c: self.assertIn("pods_exec", c["ORDER_NOTE"]))):
            with tempfile.TemporaryDirectory() as scratch:
                shutil.copytree(GITOPS / "shop", Path(scratch) / "gitops" / "shop")
                incident.TRANSITIONS[transition](Path(scratch) / "gitops" / "shop")
                after = build(Path(scratch) / "gitops" / "shop")
            (sts,) = [d for d in after if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "checkout-worker"]
            self.assertEqual(sts, baseline, transition)
            (config,) = [d for d in after if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "checkout-config"]
            check(config["data"])
        # The healthy baseline stays far below the memory limit.
        (base_config,) = [d for d in RENDERED["shop"] if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "checkout-config"]
        self.assertLess(int(base_config["data"]["BATCH_SIZE"]) * incident_record_bytes(), 8 * 1024 * 1024)
        self.assertEqual(set(base_config["data"]), {"PAYMENT_API_URL", "BATCH_SIZE", "PAYMENTS_ENDPOINT", "WORK_UNITS"})

    def test_dependency_and_performance_faults(self):
        def selected(selector, labels):
            return all(labels.get(k) == v for k, v in (selector or {}).get("matchLabels", {}).items())

        def policies(docs):
            return {d["metadata"]["name"]: d for d in docs if d["kind"] == "NetworkPolicy"}

        def workload(docs):
            return {d["metadata"]["name"]: d for d in docs if d["kind"] == "StatefulSet"}

        base = policies(RENDERED["shop"])
        worker = workload(RENDERED["shop"])["checkout-worker"]["spec"]["template"]["metadata"]["labels"]
        payments = workload(RENDERED["shop"])["payments-api"]["spec"]["template"]["metadata"]["labels"]

        def path_open(docs):
            egress, ingress = docs["worker-egress-payments"]["spec"], docs["payments-ingress-from-worker"]["spec"]
            return (selected(egress["podSelector"], worker) and selected(egress["egress"][0]["to"][0]["podSelector"], payments)
                    and selected(ingress["podSelector"], payments) and selected(ingress["ingress"][0]["from"][0]["podSelector"], worker))

        self.assertTrue(path_open(base), "the healthy baseline must permit the worker's call")
        self.assertTrue(any(selected(p["spec"]["podSelector"], worker) for p in base.values()), "default deny covers the worker")
        for transition in ("dependency-blocked", "cpu-saturation"):
            with tempfile.TemporaryDirectory() as scratch:
                shutil.copytree(GITOPS / "shop", Path(scratch) / "gitops" / "shop")
                incident.TRANSITIONS[transition](Path(scratch) / "gitops" / "shop")
                after = build(Path(scratch) / "gitops" / "shop")
            self.assertEqual(workload(after), workload(RENDERED["shop"]), transition)  # no Pod template changes
            config = {d["metadata"]["name"]: d for d in after if d["kind"] == "ConfigMap"}["checkout-config"]["data"]
            if transition == "dependency-blocked":
                self.assertFalse(path_open(policies(after)), "the fault must close the path")
                self.assertEqual(config, {d["metadata"]["name"]: d for d in RENDERED["shop"] if d["kind"] == "ConfigMap"}["checkout-config"]["data"])
                self.assertEqual({k: v for k, v in policies(after).items() if k != "payments-ingress-from-worker"},
                                 {k: v for k, v in base.items() if k != "payments-ingress-from-worker"})
            else:
                self.assertGreaterEqual(int(config["WORK_UNITS"]), 100 * 50000)
                self.assertEqual(policies(after), base)

    def test_each_later_scenario_changes_one_field(self):
        def objects(docs):
            return {(d["kind"], d["metadata"]["name"]): d for d in docs}

        def worker(docs):
            (container,) = objects(docs)["StatefulSet", "checkout-worker"]["spec"]["template"]["spec"]["containers"]
            return container

        base = objects(RENDERED["shop"])
        changed = {"image-pull": ("StatefulSet", "checkout-worker"), "readiness-probe": ("StatefulSet", "checkout-worker"),
                   "liveness-probe": ("StatefulSet", "checkout-worker"), "unschedulable": ("StatefulSet", "checkout-worker"),
                   "service-selector": ("Service", "payments-api"), "dependency-dns": ("ConfigMap", "checkout-config")}
        for transition, target in changed.items():
            with tempfile.TemporaryDirectory() as scratch:
                shutil.copytree(GITOPS / "shop", Path(scratch) / "gitops" / "shop")
                incident.TRANSITIONS[transition](Path(scratch) / "gitops" / "shop")
                after = build(Path(scratch) / "gitops" / "shop")
            self.assertEqual({k for k, v in objects(after).items() if v != base[k]}, {target}, transition)
            self.assertEqual(set(objects(after)), set(base), transition)
            if transition == "image-pull":
                self.assertNotIn("@", worker(after)["image"])
            if transition == "unschedulable":
                self.assertEqual(worker(after)["resources"]["requests"]["memory"], "32Gi")
            if transition.endswith("-probe"):
                kind = transition.split("-")[0] + "Probe"
                self.assertEqual({k: v for k, v in worker(after).items() if k != kind}, worker(RENDERED["shop"]), transition)
                self.assertEqual(worker(after)[kind]["httpGet"]["port"], 8080)

    def test_incident_text_names_only_the_symptom(self):
        # No test, synthetic or expected-answer wording reaches either investigator through the workload or the alarm.
        forbidden = re.compile(r"synthetic|fixture|demonstrat|\btest\b|crashloop|oom|root cause|payment_api_endpoint", re.I)
        texts = {"worker": (GITOPS / "shop" / "worker.py").read_text().split('"""')[2],
                 "shop manifest": (GITOPS / "shop" / "shop.yaml").read_text(),
                 "payments manifest": (GITOPS / "shop" / "payments.yaml").read_text(),
                 "payments": (GITOPS / "shop" / "payments.py").read_text()}
        terraform = ROOT / "terraform"
        texts["alarm"] = " ".join(re.findall(r'alarm_description\s*=\s*"([^"]*)"', (terraform / "monitoring.tf").read_text()))
        texts["webhook"] = " ".join(re.findall(r'\{"eventType".*\}', (terraform / "ops-agent.tf").read_text()))
        self.assertTrue(texts["alarm"] and texts["webhook"])
        for label, text in texts.items():
            self.assertEqual(forbidden.findall(text), [], label)


def incident_record_bytes():
    return int(re.search(r"^RECORD_BYTES = (\d+)", (GITOPS / "shop" / "worker.py").read_text(), re.M).group(1))


if __name__ == "__main__":
    sys.exit(not unittest.main(verbosity=1, exit=False).result.wasSuccessful())
