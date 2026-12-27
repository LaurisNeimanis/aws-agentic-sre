"""The evaluation cases are well formed, use real transitions and symptoms, and give away no cause. The runner's
receipt is one the usage reconciliation accepts."""
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kube import ROOT, load_yaml  # noqa: E402

for folder in ("scripts", "evaluation"):
    sys.path.insert(0, str(ROOT / folder))
import incident  # noqa: E402
import reconcile_bedrock_usage  # noqa: E402
import run  # noqa: E402

CASES = sorted((ROOT / "evaluation" / "scenarios").glob("*/test_case.yaml"))


class Cases(unittest.TestCase):
    def test_every_case(self):
        symptoms = set(re.findall(r"^is_(\w+)\(\)", (ROOT / "evaluation" / "shop.sh").read_text(), re.M))
        used = set()
        for path in CASES:
            (case,) = load_yaml(path)
            self.assertTrue(case["expected_output"] and case["user_prompt"], path)
            hooks = case["before_test"] + case.get("after_test", "")
            for transition in re.findall(r"shop\.sh inject (\S+)", hooks):
                self.assertIn(transition, incident.TRANSITIONS, path)
                used.add(transition)
            for symptom in re.findall(r"shop\.sh wait (\S+)", hooks):
                self.assertIn(symptom.replace("-", "_"), symptoms, path)
            if "inject" in hooks:
                self.assertIn("shop.sh recover", case["after_test"], path)
            # The question states a symptom and a time, never a cause or an object that holds one.
            self.assertNotRegex(case["user_prompt"], r"(?i)configmap|oom|memory|networkpolicy|selector|probe|cpu|image|dns|WORK_UNITS|BATCH_SIZE")
        self.assertEqual(len([c for c in CASES if "since" in load_yaml(c)[0]["user_prompt"]]), 10)
        self.assertEqual(used, set(incident.TRANSITIONS) - {"neutral-note"})

    def test_the_question_names_the_time_the_fault_arrived(self):
        started = datetime(2026, 12, 24, 10, 4, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as scratch:
            log = Path(scratch) / "before.log"
            self.assertEqual(run.since_of(log, started), started)
            log.write_text("2026-12-24T10:13:00Z Argo CD synced\nsince=2026-12-24T10:13:00Z\n")
            self.assertEqual(run.since_of(log, started), started.replace(minute=13))

    def test_the_receipt_can_be_reconciled(self):
        response = {"conversation_history": [{"role": "user"}, {"role": "assistant"}, {"role": "tool"}, {"role": "assistant"}],
                    "metadata": {"costs": {"prompt_tokens": 100, "completion_tokens": 5, "cached_tokens": 40,
                                           "cache_creation_tokens": 10, "total_cost": 0.01}}}
        when = datetime(2026, 12, 24, tzinfo=timezone.utc)
        totals, problems = reconcile_bedrock_usage.receipt_totals(run.receipt_of(response, "haiku-5-5", when, when))
        self.assertEqual(problems, [])
        self.assertEqual((totals["Invocations"], totals["InputTokenCount"]), (2, 50))


if __name__ == "__main__":
    sys.exit(not unittest.main(verbosity=1, exit=False).result.wasSuccessful())
