"""Emergency flows are simulated with local Git repositories and agents."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from acp.core import Registry, Tasks, identity
from acp.emergency.classification import classify
from acp.emergency.manager import Changes
from acp.emergency.preemption import Preemptions
from acp.emergency.quality import report
from acp.emergency.incidents import Incidents
from acp.emergency.break_glass import BreakGlass
from acp.storage import ACPError, Storage
from acp.workspace.manager import WorkspaceManager

def git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout.strip()

class EmergencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"; self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / "app.py").write_text("value = 1\n")
        git(self.repo, "add", "."); git(self.repo, "commit", "-qm", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        self.s = Storage(self.root / "state"); self.s.init()
        self.agent = Registry(self.s).register(identity(), "CODEX")

    def tearDown(self): self.tmp.cleanup()

    def test_risk_and_urgency_are_independent_and_hotfix_requires_incident(self):
        quick = classify("QUICK_FIX", {}, "LOW", "CRITICAL")
        self.assertEqual(quick["risk"], "LOW")
        self.assertEqual(quick["priority"], 9)
        self.assertEqual(classify("HOTFIX", {}, "LOW", "NORMAL")["risk"], "MEDIUM")
        self.assertEqual(classify("QUICK_FIX", {}, "LOW", "NORMAL", environment="production")["risk"], "HIGH")
        with self.assertRaises(ACPError):
            Changes(self.s).create(self.agent["agent_id"], "HOTFIX", "Fix", "why", "app.py", "tested")
        incident = Incidents(self.s).create(self.agent["agent_id"], "Outage", "service unavailable",
                                            "HIGH", "production")
        change = Changes(self.s).create(self.agent["agent_id"], "HOTFIX", "Fix outage",
                                        "urgent repair", "app.py", "regression passed",
                                        incident_id=incident["incident_id"], base_ref=self.base,
                                        environment="production", risk="LOW", urgency="URGENT", repo=self.repo)
        self.assertEqual(change["classification"]["risk"], "HIGH")
        with self.assertRaises(ACPError):
            BreakGlass(self.s).request(self.agent["agent_id"], incident["incident_id"],
                                       "merge", "main", "outage", ["GR-GIT-011"])

    def test_preemption_preserves_dirty_work_and_resumes(self):
        task = Tasks(self.s).create(self.agent["agent_id"], "normal", acceptance="done")
        Tasks(self.s).claim(task["task_id"], self.agent["agent_id"])
        workspace = WorkspaceManager(self.s, self.repo).create(self.agent["session_id"], task["task_id"],
                                                                 root=self.root / "worktrees")
        path = Path(workspace["path"])
        (path / "app.py").write_text("value = 2\n")
        (path / "new.bin").write_bytes(b"\0\xff")
        record = Preemptions(self.s).suspend(task["task_id"], self.agent["agent_id"], workspace["workspace_id"])
        self.assertEqual(self.s.read(f"tasks/{task['task_id']}.json")["state"], "SUSPENDED")
        self.assertEqual((path / "app.py").read_text(), "value = 2\n")
        self.assertEqual((path / "new.bin").read_bytes(), b"\0\xff")
        resumed = Preemptions(self.s).resume(record["preemption_id"], self.agent["agent_id"])
        self.assertEqual(resumed["task"]["state"], "ASSIGNED")
        self.assertEqual(git(path, "rev-parse", "HEAD"), self.base)

    def test_quick_fix_gate_and_high_risk_fail_closed(self):
        low = Changes(self.s).create(self.agent["agent_id"], "QUICK_FIX", "Fix typo", "minor defect",
                                     "app.py", "unit test", risk="LOW")
        workspace = WorkspaceManager(self.s, self.repo).create(self.agent["session_id"], low["task_id"],
                                                                 root=self.root / "worktrees")
        for state in ("PLANNED", "IMPLEMENTING"):
            Changes(self.s).transition(low["change_id"], self.agent["agent_id"], state)
        path = Path(workspace["path"])
        commit = git(path, "rev-parse", "HEAD")
        self.s.publish("qa/test-runs/focused.json", {"run_id": "focused", "task_id": low["task_id"],
                                                      "commit": commit, "outcome": "PASSED"})
        Changes(self.s).evidence(low["change_id"], self.agent["agent_id"], workspace["workspace_id"],
                                 run_ids=["focused"])
        item = self.s.read(f"changes/records/{low['change_id']}.json")
        self.assertTrue(report(self.s, item)["passed"])
        for state in ("VALIDATING", "AWAITING_APPROVAL", "READY_TO_MERGE"):
            Changes(self.s).transition(low["change_id"], self.agent["agent_id"], state)
        with self.assertRaises(ACPError):
            Changes(self.s).transition(low["change_id"], self.agent["agent_id"], "INTEGRATED")
        high = classify("EMERGENCY_CHANGE", {}, "LOW", "CRITICAL")
        self.assertEqual(high["risk"], "HIGH")

    def test_hotfix_workspace_does_not_change_original_session(self):
        normal = Tasks(self.s).create(self.agent["agent_id"], "normal")
        Tasks(self.s).claim(normal["task_id"], self.agent["agent_id"])
        original = WorkspaceManager(self.s, self.repo).create(self.agent["session_id"], normal["task_id"],
                                                               root=self.root / "worktrees")
        original_path = Path(original["path"])
        (original_path / "unsaved.txt").write_text("ongoing work")
        hotfix_agent = Registry(self.s).register(identity(), "CLAUDE")
        incident = Incidents(self.s).create(hotfix_agent["agent_id"], "Outage", "service down",
                                            "HIGH", "production")
        change = Changes(self.s).create(hotfix_agent["agent_id"], "HOTFIX", "repair",
                                        "correct outage", "app.py", "verified by QA",
                                        incident_id=incident["incident_id"], base_ref=self.base,
                                        environment="production", repo=self.repo)
        hotfix = Changes(self.s).workspace(change["change_id"], hotfix_agent["agent_id"],
                                          self.repo, self.root / "worktrees")
        self.assertNotEqual(hotfix["path"], original["path"])
        self.assertEqual(git(Path(hotfix["path"]), "rev-parse", "HEAD"), self.base)
        self.assertTrue((original_path / "unsaved.txt").exists())
        self.assertEqual(git(original_path, "branch", "--show-current"), original["branch"])
        Changes(self.s).transition(change["change_id"], hotfix_agent["agent_id"], "IMPLEMENTING")
        Changes(self.s).transition(change["change_id"], hotfix_agent["agent_id"], "VALIDATING")
        Changes(self.s).evidence(change["change_id"], hotfix_agent["agent_id"], hotfix["workspace_id"])
        Changes(self.s).transition(change["change_id"], hotfix_agent["agent_id"], "AWAITING_APPROVAL")
        gate = report(self.s, self.s.read(f"changes/records/{change['change_id']}.json"))
        self.assertFalse(gate["passed"])
        self.assertFalse(gate["checks"]["multi_eyes"])
        self.assertFalse(gate["checks"]["qa_certification"])
        with self.assertRaises(ACPError):
            Changes(self.s).transition(change["change_id"], hotfix_agent["agent_id"], "READY_TO_MERGE")

if __name__ == "__main__": unittest.main()
