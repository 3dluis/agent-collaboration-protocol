import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from acp.core import identity
from acp.sessions.bootstrap import end, start
from acp.storage import ACPError, Storage
from acp.tasks.assignment import TaskAssignments
from acp.supervision.task_monitor import TaskMonitor

class DistributedTasksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"; self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.old = os.environ.get("ACP_HOME")
        os.environ["ACP_HOME"] = str(Path(self.tmp.name) / "state")
        self.s = Storage(); self.s.init(); self.tasks = TaskAssignments(self.s)

    def tearDown(self):
        if self.old is None: os.environ.pop("ACP_HOME", None)
        else: os.environ["ACP_HOME"] = self.old
        self.tmp.cleanup()

    def test_offline_assignment_accepted_by_new_session(self):
        sender = start(self.s, "CODEX", project="P")
        sid = sender["session_id"]
        aid = self.s.read(f"sessions/{sid}.json")["agent_id"]
        task = self.tasks.create(aid, "Implement feature", acceptance="test passes", project="P")
        self.tasks.assign(task["task_id"], aid, mode="USER_ASSIGNMENT", recipient=identity())
        end(self.s, sid)
        receiver = start(self.s, "CLAUDE", project="P")
        rid = receiver["session_id"]
        self.assertEqual(task["task_id"], self.tasks.inbox(rid)[0]["task_id"])
        accepted = self.tasks.accept(task["task_id"], rid)
        self.assertEqual(1, accepted["execution_epoch"])
        self.assertEqual("IN_PROGRESS", self.tasks.start(task["task_id"], rid, 1)["state"])
        with self.assertRaises(ACPError): self.tasks.start(task["task_id"], rid, 0)
        self.tasks.progress(task["task_id"], rid, 1, {"summary": "implemented"})
        self.assertEqual("UNDER_REVIEW", self.tasks.submit_result(task["task_id"], rid, 1,
                         {"deliverables": ["commit"], "evidence": ["test log"]})["state"])
        monitor = TaskMonitor(self.s)
        self.assertFalse(monitor.status(task["task_id"], rid)["results"][0]["verified"])
        self.assertEqual("CORRECTION_REQUIRED",
                         monitor.request_correction(task["task_id"], rid, "add edge case")["state"])

    def test_cross_user_denied_by_default(self):
        sender = start(self.s, "CODEX")
        aid = self.s.read(f"sessions/{sender['session_id']}.json")["agent_id"]
        task = self.tasks.create(aid, "Other user's work", acceptance="evidence")
        with self.assertRaises(ACPError):
            self.tasks.assign(task["task_id"], aid, mode="USER_ASSIGNMENT", recipient="uid:999999")

if __name__ == "__main__": unittest.main()
