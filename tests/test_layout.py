"""Layout and contract checks. Run: python3 -m unittest discover -s tests

- The repository depends on no local workspace path, agent task or private record, and its relative links resolve.
- The Terraform foundation and the Kubernetes manifests agree on every value they share (the cluster contract).
- The CI workflow pins every action to a commit.
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from kube import GITOPS, ROOT, build, load_yaml  # noqa: E402
import bootstrap  # noqa: E402

HOLMES = GITOPS / "holmes"
TERRAFORM = ROOT / "terraform"
FORBIDDEN = re.compile(r"/Users/|/home/[a-z]|agent-tasks|\btasks/0\d\d|\bTask 0\d\d|\b005R\b|REVIEW\.md|OWNER-DECISION|lima|gitops/eks|local-gitops",
                       re.I)


def tracked_and_new():
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--cached", "--others", "--exclude-standard"],
                         check=True, capture_output=True, text=True).stdout
    return [ROOT / p for p in out.splitlines() if (ROOT / p).is_file()]


def terraform_text():
    return "\n".join(p.read_text() for p in sorted(TERRAFORM.glob("*.tf")))


class Layout(unittest.TestCase):
    def test_self_contained(self):
        found = []
        for path in tracked_and_new():
            if path.suffix in (".lock", ".png") or path.name in ("test_layout.py", ".terraform.lock.hcl", "THIRD-PARTY.md"):
                continue
            text = path.read_text(errors="replace")
            found += [f"{path.relative_to(ROOT)}:{n}" for n, line in enumerate(text.splitlines(), 1) if FORBIDDEN.search(line)]
        self.assertEqual(found, [])

    def test_relative_links_resolve(self):
        broken = []
        for path in tracked_and_new():
            if path.suffix != ".md":
                continue
            for target in re.findall(r"\]\((?!https?:|mailto:|#)([^)#\s]+)", path.read_text()):
                if not (path.parent / target).exists():
                    broken.append(f"{path.relative_to(ROOT)} -> {target}")
        self.assertEqual(broken, [])

    def test_release_files_exist(self):
        for name in ("README.md", "LICENSE", "NOTICE", "THIRD-PARTY.md", ".github/workflows/ci.yml", ".tflint.hcl"):
            self.assertTrue((ROOT / name).is_file(), name)

    def test_ci_pins_every_action_to_a_commit(self):
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
        uses = re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)", workflow, re.M)
        self.assertTrue(uses)
        for use in uses:
            self.assertRegex(use, r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$", use)
        # CI needs no cloud credential.
        self.assertNotRegex(workflow, r"aws-actions|AWS_ACCESS_KEY|AWS_SECRET|role-to-assume|id-token")
        self.assertNotIn("secrets.", workflow)
        self.assertRegex(workflow, r"(?m)^permissions:\s*\n\s+contents: read")


class ClusterContract(unittest.TestCase):
    """Values that Terraform creates and the manifests pin must be the same values."""

    def test_network_addresses(self):
        api = re.search(r"api_cidrs\s*=\s*\[([^\]]+)\]", terraform_text()).group(1)
        api_cidrs = re.findall(r'"([^"]+)"', api)
        service = re.search(r'api_service_cidr\s*=\s*"([^"]+)"', (TERRAFORM / "outputs.tf").read_text()).group(1)
        monitoring = next(d for d in build(GITOPS / "monitoring") if d["metadata"]["name"] == "operator-api-server")
        cidrs = lambda rule: sorted(b["ipBlock"]["cidr"] for b in rule["to"])  # noqa: E731
        self.assertEqual(cidrs(monitoring["spec"]["egress"][0]), sorted([*api_cidrs, service]))
        coredns = load_yaml(GITOPS / "cluster-bootstrap" / "coredns-policy.yaml")[0]
        self.assertEqual(cidrs(coredns["spec"]["egress"][0]), sorted([*api_cidrs, service]))

    def test_identities_and_workload_names(self):
        text = terraform_text()
        identities = {m[0]: (m[1], m[2]) for m in
                      re.findall(r'(\w+)\s*=\s*\{ namespace = "([^"]+)", service_account = "([^"]+)" \}', text)}
        # The chart names the ServiceAccount after the Helm release.
        release = load_yaml(GITOPS / "apps" / "holmes.yaml")[1]["spec"]["sources"][0]["helm"]["releaseName"]
        self.assertEqual(identities["agent"], ("ai-agent", release + "-holmes-service-account"))
        (sts,) = [d for d in build(GITOPS / "shop") if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "checkout-worker"]
        pod, namespace = sts["metadata"]["name"] + "-0", sts["metadata"]["namespace"]
        self.assertEqual(re.search(r'shop_pod\s*=\s*"([^"]+)"', text).group(1), pod)
        self.assertEqual(re.search(r'shop_ns\s*=\s*"([^"]+)"', text).group(1), namespace)

    def test_one_name_in_terraform_manifests_scripts_and_runbook(self):
        name = re.search(r'^  name\s*=\s*"([^"]+)"', (TERRAFORM / "network.tf").read_text(), re.M).group(1)
        (values,) = load_yaml(HOLMES / "values.yaml")
        self.assertEqual({e["name"]: e["value"] for e in values["additionalEnvVars"]}["CLUSTER_NAME"], name)
        self.assertEqual(bootstrap.ROOT, name + "-root")
        shop_sh = (ROOT / "evaluation" / "shop.sh").read_text()
        self.assertIn(f'"{name}-checkout-worker-$1"', shop_sh)
        self.assertIn(f"application {name}-shop ", shop_sh)
        self.assertIn(f"{name}-ops-agent-supplement", terraform_text())
        (binding,) = [d for d in load_yaml(GITOPS / "shop-supplement" / "ops-agent-supplement.yaml")
                      if d["kind"] == "RoleBinding"]
        self.assertEqual(binding["subjects"][0]["name"], f"{name}-ops-agent-supplement")
        # The emergency stop is an operator command: a wrong role name would leave model access open.
        roles = re.findall(r"--role-name (\S+)", (ROOT / "docs" / "operations.md").read_text())
        self.assertTrue(roles)
        self.assertEqual(set(roles), {name + "-agent"})

    def test_every_model_is_on_the_allow_list(self):
        versions = (TERRAFORM / "versions.tf").read_text()
        default = re.search(r'"approved_inference_profiles".*?default\s*=\s*\["(eu\.anthropic[^"]+)"\]', versions, re.S).group(1)
        approved = re.search(r'variable "approved_inference_profiles".*?contains\(\[(.*?)\], id\)', versions, re.S).group(1)
        (values,) = load_yaml(HOLMES / "values.yaml")
        models = {name: entry["model"].removeprefix("bedrock/converse/") for name, entry in values["modelList"].items()}
        for profile in models.values():
            self.assertIn(profile, re.findall(r'"(eu\.anthropic\.[^"]+)"', approved))
        env = {e["name"]: e["value"] for e in values["additionalEnvVars"]}
        self.assertEqual(models[env["MODEL"]], default)
        self.assertEqual({entry["aws_region_name"] for entry in values["modelList"].values()}, {"eu-north-1"})

    def test_the_log_input_reads_only_the_shop(self):
        self.assertIn("/var/log/containers/*_${local.shop_ns}_*.log", (TERRAFORM / "monitoring.tf").read_text())


if __name__ == "__main__":
    sys.exit(not unittest.main(verbosity=1, exit=False).result.wasSuccessful())
