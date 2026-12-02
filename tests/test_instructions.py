import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from acp.core import identity
from acp.instructions.manager import Instructions
from acp.sessions.bootstrap import end, start
from acp.storage import ACPError, Storage
from acp.watcher.service import Supervisor

class InstructionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"; self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.old = os.environ.get("ACP_HOME")
        os.environ["ACP_HOME"] = str(Path(self.tmp.name) / "state")
        self.s = Storage(); self.s.init(); self.instructions = Instructions(self.s)

    def tearDown(self):
        if self.old is None: os.environ.pop("ACP_HOME", None)
        else: os.environ["ACP_HOME"] = self.old
        self.tmp.cleanup()

    def _sender(self):
        record = start(self.s, "CODEX")
        sid = record["session_id"]
        return sid, self.s.read(f"sessions/{sid}.json")["agent_id"]

    def test_offline_delivery_ack_and_revocation(self):
        sid, aid = self._sender()
        doc = self.instructions.create(aid, [{"type": "USER", "value": identity()}],
                                       "GENERAL_INSTRUCTION", "ADVISORY", "Test", "Use tests",
                                       evidence_required=True)
        self.instructions.send(doc["instruction_id"], aid)
        end(self.s, sid)
        receiver = start(self.s, "CLAUDE")
        rid = receiver["session_id"]
        self.assertEqual(doc["instruction_id"], self.instructions.inbox(rid)[0]["instruction_id"])
        with self.assertRaises(ACPError):
            self.instructions.acknowledge(doc["instruction_id"], rid, "APPLIED")
        self.instructions.acknowledge(doc["instruction_id"], rid, "RECEIVED")
        self.instructions.acknowledge(doc["instruction_id"], rid, "APPLIED", "test log")
        # Revocation is restricted to the issuing session, which has ended.
        with self.assertRaises(ACPError):
            self.instructions.revoke(doc["instruction_id"], aid, "obsolete")

    def test_conflict_and_revocation(self):
        sid, aid = self._sender()
        recipient = [{"type": "USER", "value": identity()}]
        first = self.instructions.create(aid, recipient, "TECHNICAL_INSTRUCTION", "ADVISORY",
                                         "Require lint", "Run lint", scope="module",
                                         payload={"required_actions": ["LINT"]})
        self.instructions.send(first["instruction_id"], aid)
        second = self.instructions.create(aid, recipient, "TECHNICAL_INSTRUCTION", "ADVISORY",
                                          "Skip lint", "Do not lint", scope="module",
                                          payload={"forbidden_actions": ["LINT"]})
        outcome = self.instructions.send(second["instruction_id"], aid)
        self.assertEqual("CONFLICTED", outcome["status"])
        self.assertEqual([first["instruction_id"]], outcome["conflicts"])
        self.instructions.revoke(first["instruction_id"], aid, "superseded")
        self.assertFalse(any(x["instruction_id"] == first["instruction_id"]
                             for x in self.instructions.effective(sid)))

    def test_cross_user_and_mandatory_denied(self):
        _, aid = self._sender()
        with self.assertRaises(ACPError):
            self.instructions.create(aid, [{"type": "USER", "value": "uid:999999"}],
                                     "GENERAL_INSTRUCTION", "ADVISORY", "x", "y")
        with self.assertRaises(ACPError):
            self.instructions.create(aid, [{"type": "USER", "value": identity()}],
                                     "PROJECT_DIRECTIVE", "MANDATORY", "x", "y")

    def test_project_watcher_repairs_instruction_route(self):
        _, aid = self._sender()
        doc = self.instructions.create(aid, [{"type": "USER", "value": identity()}],
                                       "GENERAL_INSTRUCTION", "ADVISORY", "A", "B")
        # Simulate interruption after status publication and before routing.
        self.s.mutate(f"instructions/status/{doc['instruction_id']}.json",
                      lambda x: {**x, "status": "ISSUED"})
        result = Supervisor(self.s, scope="project").run(once=True)
        self.assertEqual(1, result["summary"]["instructions"]["repaired_instruction_routes"])

if __name__ == "__main__": unittest.main()
