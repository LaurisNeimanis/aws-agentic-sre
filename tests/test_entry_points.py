"""Every command-line entry point starts from a fresh interpreter. Host only."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class EveryEntryPointStarts(unittest.TestCase):
    def test_each_script_starts_in_a_fresh_interpreter(self):
        # The tests add the module paths themselves, which would hide a script that cannot find them when run directly.
        for script in ("scripts/incident.py", "scripts/bootstrap.py", "scripts/reconcile_bedrock_usage.py", "evaluation/run.py"):
            done = subprocess.run([sys.executable, "-B", "-I", str(ROOT / script), "--help"], capture_output=True, text=True)
            self.assertEqual((done.returncode, "usage:" in done.stdout), (0, True), (script, done.stderr[-300:]))


if __name__ == "__main__":
    sys.exit(not unittest.main(verbosity=1, exit=False).result.wasSuccessful())
