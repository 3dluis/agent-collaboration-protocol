import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from acp.core import identity
from acp.storage import Storage


class LocalLabTest(unittest.TestCase):
    def test_offline_delivery_across_processes_and_env_spoof(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "state"
            Storage(home).init()
            env = {**os.environ, "ACP_HOME": str(home), "USER": "spoofed-account",
                   "LOGNAME": "spoofed-account"}
            def worker(*args):
                result = subprocess.run([sys.executable, "-m", "lab.multiuser_probe", *args],
                                        env=env, capture_output=True, text=True)
                self.assertEqual(0, result.returncode, result.stderr)
                return json.loads(result.stdout)
            sender = worker("--agent-type", "CODEX", "--recipient-principal", identity())
            receiver = worker("--agent-type", "CLAUDE", "--expect-sender-principal", identity())
            copilot = worker("--agent-type", "COPILOT", "--expect-sender-principal", identity())
            self.assertEqual(identity(), sender["principal"])
            self.assertEqual(identity(), receiver["principal"])
            self.assertEqual(identity(), copilot["principal"])
            self.assertNotEqual(sender["pid"], receiver["pid"])
            self.assertEqual(sender["sent_message_id"], receiver["received_message_id"])
            self.assertEqual(sender["sent_message_id"], copilot["received_message_id"])
