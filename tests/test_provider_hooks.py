"""Contract simulation for provider lifecycle adapters; no native agent process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from acp.storage import Storage

ROOT = Path(__file__).resolve().parents[1]

class ProviderHookTests(unittest.TestCase):
    def test_copilot_start_end_reuses_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "shared"
            Storage(home).init()
            env = {**os.environ, "ACP_HOME": str(home)}
            hook = ROOT / "bin/acp-copilot-hook.py"
            payload = json.dumps({"sessionId": "native-test-123", "source": "startup"})
            def call(event):
                return subprocess.run([sys.executable, str(hook), event], input=payload, text=True,
                                      capture_output=True, cwd=ROOT, env=env)
            first = call("start")
            self.assertEqual(first.returncode, 0, first.stderr)
            second = call("start")
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(first.stdout, second.stdout)
            self.assertIn("ACP session", json.loads(first.stdout)["additionalContext"])
            end = call("end")
            self.assertEqual(end.returncode, 0, end.stderr)
            sessions = Storage(home).list("sessions")
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["status"], "SUSPENDED")

if __name__ == "__main__": unittest.main()
