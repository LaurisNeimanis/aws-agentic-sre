"""Checks of the Argo CD bootstrap renderer: a release is pinned to one commit, only the shop follows a mutable ref."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from kube import GITOPS, PARTS, ROOT, load_yaml  # noqa: E402
import bootstrap  # noqa: E402

REPO = "https://github.com/example/platform.git"
SHA = "0123456789abcdef0123456789abcdef01234567"


def patches(manifest):
    out = {}
    for item in manifest["items"][1]["spec"]["source"]["kustomize"]["patches"]:
        if not item["patch"].startswith("["):
            continue  # a deletion of an unselected part
        out.setdefault(item["target"]["name"], {})[item["target"]["kind"]] = json.loads(item["patch"])
    return out


class Bootstrap(unittest.TestCase):
    def test_parts_match_the_application_files(self):
        self.assertEqual(set(bootstrap.PARTS), set(PARTS))
        self.assertEqual({p.stem for p in (GITOPS / "apps").glob("*.yaml")} - {"kustomization"}, set(PARTS))
        for part in PARTS:
            self.assertTrue((GITOPS / part).is_dir(), part)

    def test_every_part_is_pinned_except_the_shop(self):
        manifest = bootstrap.bootstrap(REPO, SHA, shop_revision="incident")
        for part, items in ((n.removeprefix("aws-agentic-sre-"), p) for n, p in patches(manifest).items()):
            values = {o["path"]: o["value"] for o in items["Application"]}
            sources = ["/spec/sources/1", "/spec/sources/2"] if part == "holmes" else ["/spec/source"]
            for source in sources:
                self.assertEqual(values[source + "/repoURL"], REPO, part)
                self.assertEqual(values[source + "/targetRevision"], "incident" if part == "shop" else SHA, part)
            # The chart source keeps its own repository and version.
            self.assertFalse([p for p in values if p.startswith("/spec/sources/0")], part)
            self.assertEqual(next(o["value"] for o in items["AppProject"]), REPO)
        root = manifest["items"][1]["spec"]["source"]
        self.assertEqual((root["repoURL"], root["targetRevision"], root["path"]), (REPO, SHA, "gitops/apps"))
        default = patches(bootstrap.bootstrap(REPO, SHA))["aws-agentic-sre-shop"]["Application"]
        self.assertEqual(next(o["value"] for o in default if o["path"].endswith("targetRevision")), SHA)

    def test_automation_follows_the_flag(self):
        for autosync in (False, True):
            applications = patches(bootstrap.bootstrap(REPO, SHA, autosync))
            for name, items in applications.items():
                automated = [o for o in items["Application"] if "automated" in o["path"] or o["path"] == "/spec/syncPolicy"]
                if name == "aws-agentic-sre-namespaces":
                    self.assertEqual(automated[0]["value"], {"automated": {"selfHeal": True}})
                else:
                    self.assertEqual(bool(automated), autosync, name)
                    if autosync:
                        self.assertEqual(automated[0]["value"], {"prune": True, "selfHeal": True})

    def test_the_command_line_refuses_a_mutable_release_pin(self):
        script = str(ROOT / "scripts" / "bootstrap.py")
        for args in (["--revision", "main"], ["--revision", SHA[:39]], ["--revision", SHA, "--shop-revision", "a b"],
                     ["--revision", SHA, "--repo", "https://user:secret@example.com/x.git"]):
            run = subprocess.run([sys.executable, "-I", script, "--repo", REPO, *args],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 2, args)
        run = subprocess.run([sys.executable, "-I", script, "--repo", REPO, "--revision", SHA, "--shop-revision", "incident"],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        # The incident branch is required, and a commit is not a branch: a fault and its revert must reach the shop.
        for shop in ([], ["--shop-revision", SHA]):
            run = subprocess.run([sys.executable, "-I", script, "--repo", REPO, "--revision", SHA, *shop],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 2, shop)

    def test_the_root_prunes_and_records_every_selection(self):
        manifest = bootstrap.bootstrap(REPO, SHA, shop_revision="incident", ops_agent_supplement=True)
        root = manifest["items"][1]
        self.assertEqual(root["spec"]["syncPolicy"], {"automated": {"prune": True, "selfHeal": True}})
        self.assertEqual(bootstrap.selections_of(manifest), {
            "repo": REPO, "revision": SHA, "shop_revision": "incident", "autosync": False,
            "ops_agent_supplement": True})

    def test_a_transition_from_the_live_root_changes_only_what_it_names(self):
        import contextlib
        import io
        import tempfile

        def render(*argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                bootstrap.main(list(argv))
            return json.loads(out.getvalue())
        first = render("--repo", REPO, "--revision", SHA, "--shop-revision", "incident", "--ops-agent-read-networkpolicies")
        with tempfile.TemporaryDirectory() as scratch:
            live = Path(scratch) / "root.json"
            live.write_text(json.dumps(first["items"][1]))  # as kubectl get application -o json returns it
            autosync = render("--from-root", str(live), "--autosync")
        before = bootstrap.selections_of(first)
        self.assertEqual(bootstrap.selections_of(autosync), before | {"autosync": True})
        shop = patches(autosync)["aws-agentic-sre-shop"]["Application"]
        self.assertEqual(next(o["value"] for o in shop if o["path"].endswith("/path")), "gitops/shop-supplement")
        # With autosync, every workload Application prunes.
        for name, items in patches(autosync).items():
            if name != "aws-agentic-sre-namespaces":
                self.assertIn({"op": "add", "path": "/spec/syncPolicy/automated", "value": {"prune": True, "selfHeal": True}}, items["Application"], name)

    def test_committed_manifests_carry_a_placeholder_repository(self):
        # The real URL is an input of the bootstrap, never committed: a deployment that forgets it fails instead of following
        # someone else's repository.
        for part in PARTS:
            for doc in load_yaml(GITOPS / "apps" / (part + ".yaml")):
                sources = doc["spec"].get("sources") or [doc["spec"].get("source")]
                urls = doc["spec"].get("sourceRepos") or [s["repoURL"] for s in sources]
                urls = [u for u in urls if u != "https://robusta-charts.storage.googleapis.com"]
                self.assertEqual(set(urls), {"https://git.example.invalid/OWNER/aws-agentic-sre.git"}, part)

    def test_the_shop_project_confines_the_mutable_ref(self):
        project = next(d for d in load_yaml(GITOPS / "apps" / "shop.yaml") if d["kind"] == "AppProject")
        self.assertEqual([d["namespace"] for d in project["spec"]["destinations"]], ["shop"])
        self.assertEqual(project["spec"]["clusterResourceWhitelist"], [])
        kinds = {w["kind"] for w in project["spec"]["namespaceResourceWhitelist"]}
        self.assertEqual(kinds, {"Service", "ConfigMap", "StatefulSet", "NetworkPolicy", "Role", "RoleBinding"})


if __name__ == "__main__":
    sys.exit(not unittest.main(verbosity=1, exit=False).result.wasSuccessful())
