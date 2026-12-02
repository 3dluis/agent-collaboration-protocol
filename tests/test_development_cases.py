import os
import multiprocessing
import subprocess
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from acp.core import identity
from acp.development_cases.manager import Cases
from acp.sessions.bootstrap import start
from acp.storage import ACPError, Storage
from acp.tasks.assignment import TaskAssignments
from acp.workspace.manager import WorkspaceManager
from acp.changesets.manifest import Manifests
from acp.artifacts.registry import Artifacts
from acp.approvals.manager import Approvals
from acp.guardrail_registry import evaluate, materialize
from acp.messaging.service import ReliableMessages
from acp.presence.service import Presence


def _link_case(home, agent, source, target, barrier, out):
    os.environ["ACP_HOME"] = home
    barrier.wait()
    try:
        Cases(Storage()).add_dependency(source, agent, target)
        out.put("linked")
    except ACPError as exc:
        out.put(str(exc))


class DevelopmentCasesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.prior = os.environ.get("ACP_HOME")
        os.environ["ACP_HOME"] = str(Path(self.temp.name) / "state")
        self.s = Storage(); self.s.init()
        self.session = start(self.s, "CODEX", project="P")
        self.sid = self.session["session_id"]
        self.agent = self.s.read(f"sessions/{self.sid}.json")["agent_id"]
        self.cases = Cases(self.s)

    def tearDown(self):
        if self.prior is None: os.environ.pop("ACP_HOME", None)
        else: os.environ["ACP_HOME"] = self.prior
        self.temp.cleanup()

    def test_membership_session_and_task_scope(self):
        record = self.cases.create(self.agent, "Feature", "One feature", case_id="EXT-1",
                                   acceptance="tests", resources=["file:src/api.py"])
        self.assertEqual(identity(), record["coordinator_principal"])
        with self.assertRaises(ACPError):
            self.cases.add_member("EXT-1", self.agent, "uid:99999", "developer")
        with self.assertRaises(ACPError):
            start(self.s, "CLAUDE", project="other", case_id="EXT-1")
        task_engine = TaskAssignments(self.s)
        with self.assertRaises(ACPError):
            task_engine.create(self.agent, "Scoped", acceptance="tests", case_id="EXT-1")
        self.cases.activate_session("EXT-1", self.sid)
        task = task_engine.create(self.agent, "Scoped", acceptance="tests", case_id="EXT-1")
        self.assertEqual("EXT-1", task["case_id"])
        task_engine.assign(task["task_id"], self.agent, mode="USER_ASSIGNMENT", recipient=identity())
        self.assertEqual([], task_engine.inbox(start(self.s, "CLAUDE", project="P")["session_id"]))
        scoped = start(self.s, "COPILOT", project="P", case_id="EXT-1")
        self.assertEqual("EXT-1", scoped["active_case_id"])
        self.assertEqual(task["task_id"], task_engine.inbox(scoped["session_id"])[0]["task_id"])
        implicit = task_engine.create(self.agent, "Implicit scope", acceptance="tests")
        self.assertEqual("EXT-1", implicit["case_id"])
        with self.assertRaises(ACPError):
            self.cases.transition("EXT-1", self.agent, "IN_PROGRESS")
        self.assertEqual("REQUIREMENTS_ANALYSIS",
                         self.cases.transition("EXT-1", self.agent, "REQUIREMENTS_ANALYSIS")["state"])

    def test_dependency_cycle_and_global_overlap(self):
        for cid in ("A", "B"):
            self.cases.create(self.agent, cid, cid, case_id=cid, acceptance="tests",
                              resources=["file:src/shared.py"])
        self.cases.add_dependency("A", self.agent, "B")
        with self.assertRaises(ACPError): self.cases.add_dependency("B", self.agent, "A")
        self.assertEqual(["B"], self.cases.require_member("A")["dependencies"])
        self.assertEqual("B", self.cases.overlaps("A")[0]["case_id"])
        self.assertIn("B", self.cases.graph("A")["nodes"])

    def test_concurrent_dependency_cycle_is_rejected(self):
        for cid in ("A", "B"):
            self.cases.create(self.agent, cid, cid, case_id=cid, acceptance="tests")
        ctx = multiprocessing.get_context("spawn")
        barrier, out = ctx.Barrier(2), ctx.Queue()
        processes = [ctx.Process(target=_link_case,
                        args=(str(self.s.root), self.agent, a, b, barrier, out))
                     for a, b in (("A", "B"), ("B", "A"))]
        for process in processes: process.start()
        for process in processes: process.join(10)
        self.assertTrue(all(p.exitcode == 0 for p in processes))
        outcomes = [out.get(timeout=2) for _ in processes]
        self.assertEqual(1, outcomes.count("linked"))
        self.assertEqual(1, sum("cycle" in x for x in outcomes))

    def test_case_messages_reach_only_active_member_sessions(self):
        self.cases.create(self.agent, "Case", "Description", case_id="C",
                          acceptance="tests")
        self.cases.activate_session("C", self.sid)
        other = start(self.s, "CLAUDE", project="P")
        scoped = start(self.s, "COPILOT", project="P", case_id="C")
        message = ReliableMessages(self.s).send(self.agent,
                  [{"type": "CASE", "value": "C"}], "CASE_UPDATE", {"summary": "ready"})
        scoped_agent = self.s.read(f"sessions/{scoped['session_id']}.json")["agent_id"]
        other_agent = self.s.read(f"sessions/{other['session_id']}.json")["agent_id"]
        self.assertEqual(message["message_id"], ReliableMessages(self.s).inbox(scoped_agent)[0]["message_id"])
        self.assertEqual([], ReliableMessages(self.s).inbox(other_agent))
        with self.assertRaises(ACPError):
            ReliableMessages(self.s).send(other_agent, [{"type": "CASE", "value": "C"}],
                                          "CASE_UPDATE", {"summary": "unauthorized"})

    def test_hierarchical_resource_conflict_is_persistent_and_notified(self):
        self.cases.create(self.agent, "A", "Description", case_id="A", acceptance="tests",
                          resources=["dir:src/payments"])
        self.cases.create(self.agent, "B", "Description", case_id="B", acceptance="tests",
                          resources=["file:src/payments/service.py"])
        conflicts = self.cases.conflicts("B")
        self.assertEqual(1, len(conflicts))
        self.assertEqual("POTENTIAL", conflicts[0]["state"])
        self.assertEqual({"A", "B"}, set(conflicts[0]["case_ids"]))
        self.assertEqual(1, len(self.cases.conflicts("A")))
        self.assertTrue(any(n["type"] == "CASE_RESOURCE_CONFLICT" for n in Presence(self.s).notifications()))
        conflict_id = conflicts[0]["conflict_id"]
        self.s.path(f"development-cases/conflicts/{conflict_id}.json").unlink()
        from acp.watcher.service import Supervisor
        self.assertEqual(1, Supervisor(self.s, scope="project").tick()["case_conflicts"]["created"])
        self.assertEqual(1, len(self.cases.conflicts("A")))

    def test_declarative_registration_and_conflict_reconciliation(self):
        declaration = {"apiVersion": "acp.dev/v1", "kind": "DevelopmentCase",
                       "metadata": {"id": "EXT-77", "name": "External"},
                       "spec": {"acceptance_criteria": "verified", "resources": ["file:src/shared.py"],
                                "requirements": ["REQ-1"], "risk": "MEDIUM"}}
        record = self.cases.register(self.agent, declaration)
        self.assertEqual("EXT-77", record["case_id"])
        self.assertEqual("MEDIUM", record["risk"])
        self.assertEqual(["REQ-1"], record["requirements"])
        self.assertEqual(64, len(record["declaration_hash"]))
        with self.assertRaises(ACPError):
            self.cases.register(self.agent, {**declaration, "spec": {**declaration["spec"], "permissions": ["admin"]}})
        self.cases.create(self.agent, "other", "", case_id="B", acceptance="done",
                          resources=["dir:src"])
        self.assertEqual(0, self.cases.reconcile_conflicts()["created"])
        self.assertEqual(1, len(self.cases.conflicts("EXT-77")))
        self.assertIn("resource_conflicts", self.cases.report("EXT-77")["unmet"])

    def test_case_task_uses_isolated_workspace_and_bounded_changeset(self):
        repo = Path(self.temp.name) / "repo"; repo.mkdir()
        def git(*arguments):
            return subprocess.run(["git", *arguments], cwd=repo, check=True,
                                  capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        git("config", "user.email", "case@example.invalid")
        git("config", "user.name", "Case")
        (repo / "src").mkdir(); (repo / "src" / "a.py").write_text("value = 1\n")
        (repo / "other.py").write_text("value = 0\n")
        (repo / "config" / "acp").mkdir(parents=True)
        (repo / "config" / "acp" / "integration.json").write_text(json.dumps({
            "required_checks": {"diff_check": ["git", "diff", "--check"]},
            "require_review": False, "require_leases": False,
            "protected_branches": []}))
        git("add", "."); git("commit", "-qm", "base")
        self.cases.create(self.agent, "A", "", case_id="A", acceptance="tests",
                          resources=["dir:src"])
        self.cases.activate_session("A", self.sid)
        tasks = TaskAssignments(self.s)
        with self.assertRaises(ACPError):
            tasks.create(self.agent, "outside", acceptance="tests", resources=["file:other.py"])
        task = tasks.create(self.agent, "inside", acceptance="tests",
                            resources=["file:src/a.py"])
        tasks.assign(task["task_id"], self.agent, mode="USER_ASSIGNMENT", recipient=identity())
        epoch = tasks.accept(task["task_id"], self.sid)["execution_epoch"]
        with self.assertRaises(ACPError): tasks.start(task["task_id"], self.sid, epoch)
        # This mock isolates the Git plumbing; it is not evidence of a real approval.
        self.s.mutate("development-cases/registry/A.json", lambda x: {**x, "state": "READY"})
        with patch.object(Cases, "approval_valid", return_value=True):
            tasks.start(task["task_id"], self.sid, epoch)
            workspaces = WorkspaceManager(self.s, repo)
            workspace = workspaces.create(self.sid, task["task_id"], root=Path(self.temp.name) / "worktrees")
            self.assertEqual("A", workspace["case_id"])
            changeset = Manifests(self.s).propose(self.sid, task["task_id"], workspace["workspace_id"],
                                                   "change", {"files": ["src/a.py"]})
            self.assertEqual("A", changeset["case_id"])
            from acp.integration.merge_queue import MergeQueue
            queue = MergeQueue(self.s).enqueue(changeset["changeset_id"], self.agent,
                                               git("branch", "--show-current"))
            self.assertFalse(MergeQueue(self.s).validate(queue["queue_id"])["checks"]["case_scope"])
            with self.assertRaises(ACPError):
                Manifests(self.s).expand(changeset["changeset_id"], self.sid,
                                         {"files": ["other.py"]})
            (repo / "config" / "acp" / "integration.json").write_text(json.dumps({
                "required_checks": {"diff_check": ["git", "diff", "--check"]},
                "require_review": True, "require_leases": False,
                "protected_branches": []}))
            with self.assertRaisesRegex(ACPError, "policy or authority generation changed"):
                workspaces.validate(workspace["workspace_id"], self.sid, for_write=True)
            self.s.mutate(f"tasks/registry/{task['task_id']}.json",
                          lambda x: {**x, "state": "PAUSED"})
            with self.assertRaises(ACPError):
                workspaces.validate(workspace["workspace_id"], self.sid, for_write=True)
            self.s.mutate("development-cases/registry/A.json", lambda x: {**x, "state": "IN_PROGRESS"})
            with self.assertRaises(ACPError): self.cases.transition("A", self.agent, "SUSPENDED")

    def test_ot_case_workspace_uses_unique_case_branch(self):
        repo = Path(self.temp.name) / "repo-ot"; repo.mkdir()
        def git(*arguments):
            return subprocess.run(["git", *arguments], cwd=repo, check=True,
                                  capture_output=True, text=True).stdout.strip()
        git("init", "-q")
        git("config", "user.email", "case@example.invalid")
        git("config", "user.name", "Case")
        (repo / "a.py").write_text("value = 1\n")
        git("add", "."); git("commit", "-qm", "base")
        git("branch", "hotfix/OT-42")
        self.cases.create(self.agent, "OT", "", case_id="OT-42", acceptance="tests",
                          resources=["file:a.py"])
        self.cases.activate_session("OT-42", self.sid)
        tasks = TaskAssignments(self.s)
        task = tasks.create(self.agent, "fix", acceptance="tests", resources=["file:a.py"])
        tasks.assign(task["task_id"], self.agent, mode="USER_ASSIGNMENT", recipient=identity())
        epoch = tasks.accept(task["task_id"], self.sid)["execution_epoch"]
        self.s.mutate("development-cases/registry/OT-42.json", lambda x: {**x, "state": "READY"})
        with patch.object(Cases, "approval_valid", return_value=True):
            tasks.start(task["task_id"], self.sid, epoch)
            with self.assertRaises(ACPError):
                WorkspaceManager(self.s, repo).create(
                    self.sid, task["task_id"], root=Path(self.temp.name) / "missing-official")
            workspace = WorkspaceManager(self.s, repo).create(
                self.sid, task["task_id"], root=Path(self.temp.name) / "worktrees",
                branch_kind="hotfix")
        self.assertTrue(workspace["branch"].startswith("acp/OT-42/"))
        self.assertEqual("hotfix/OT-42", workspace["official_branch"])
        self.assertTrue(workspace["context_vector_id"])
        self.assertEqual(workspace["branch"],
                         subprocess.run(["git", "branch", "--show-current"], cwd=workspace["path"],
                                        capture_output=True, text=True, check=True).stdout.strip())
        original = git("branch", "--show-current")
        git("switch", "hotfix/OT-42")
        (repo / "a.py").write_text("value = 2\n")
        git("add", "a.py"); git("commit", "-qm", "concurrent case change")
        git("switch", original)
        with patch.object(Cases, "approval_valid", return_value=True):
            with self.assertRaises(ACPError):
                WorkspaceManager(self.s, repo).validate(workspace["workspace_id"], self.sid,
                                                        for_write=True)

    def test_case_approval_requires_exact_plan_and_independent_quorum(self):
        root = Path(self.temp.name)
        (root / "plan.md").write_text("approved candidate")
        artifact = Artifacts(self.s).register(self.agent, "IMPLEMENTATION_PLAN", root,
                                              ["plan.md"])
        case = self.cases.create(self.agent, "A", "", case_id="A", acceptance="tests",
                                 details={"plan_ref": artifact["artifact_id"]})
        self.cases.transition("A", self.agent, "REQUIREMENTS_ANALYSIS")
        self.cases.transition("A", self.agent, "PLANNING")
        self.cases.transition("A", self.agent, "PENDING_APPROVAL")
        scope = f"case:A:{case['scope_hash']}"
        request = Approvals(self.s).request(artifact["artifact_id"], self.agent,
                                            {"kind": "TWO_EYES", "human_required": 0},
                                            operation="case_approve", scope=scope)
        with self.assertRaises(ACPError):
            self.cases.transition("A", self.agent, "APPROVED")
        from acp.execution.gate import ExecutionGate
        with self.assertRaises(ACPError):
            ExecutionGate(self.s).authorize(request["request_id"], self.agent,
                                            "case_approve", scope)
        self.s.mutate("development-cases/registry/A.json",
                      lambda x: {**x, "acceptance_criteria": "changed"})
        with self.assertRaises(ACPError):
            self.cases.transition("A", self.agent, "APPROVED", authorization_id="fake")

    def test_cross_user_membership_requires_trusted_exact_grant(self):
        self.cases.create(self.agent, "A", "", case_id="A", acceptance="tests")
        policy = Path(self.temp.name) / "case-policy.json"
        policy.write_text(json.dumps({"version": 1, "case_management": {
            "cross_user_membership": True,
            "membership_grants": [{"coordinator": identity(), "member": "uid:99999",
                                   "project": "P", "case_id": "A", "roles": ["developer"]}]}}))
        prior = os.environ.get("ACP_CASE_POLICY")
        os.environ["ACP_CASE_POLICY"] = str(policy)
        try:
            with self.assertRaises(ACPError):
                self.cases.add_member("A", self.agent, "uid:99999", "developer")
            with patch("acp.security.trusted_policy.administrator_owned", return_value=True):
                self.assertIn("uid:99999", self.cases.add_member("A", self.agent,
                                                       "uid:99999", "developer")["members"])
                with self.assertRaises(ACPError):
                    self.cases.add_member("A", self.agent, "uid:88888", "developer")
        finally:
            if prior is None: os.environ.pop("ACP_CASE_POLICY", None)
            else: os.environ["ACP_CASE_POLICY"] = prior

    def test_scope_expansion_invalidates_pending_context_and_detects_conflict(self):
        self.cases.create(self.agent, "A", "", case_id="A", acceptance="tests",
                          resources=["file:src/a.py"])
        self.cases.create(self.agent, "B", "", case_id="B", acceptance="tests",
                          resources=["file:src/b.py"])
        self.assertEqual([], self.cases.conflicts("A"))
        self.cases.transition("A", self.agent, "REQUIREMENTS_ANALYSIS")
        self.cases.transition("A", self.agent, "PLANNING")
        self.cases.transition("A", self.agent, "PENDING_APPROVAL")
        original_hash = self.cases.read("A")["scope_hash"]
        updated = self.cases.expand_resources("A", self.agent, ["dir:src"])
        self.assertNotEqual(original_hash, updated["scope_hash"])
        self.assertEqual("PLANNING", updated["state"])
        self.assertEqual(1, len(self.cases.conflicts("B")))
        self.cases.transition("A", self.agent, "PENDING_APPROVAL")
        version_before = self.cases.read("A")["scope_hash"]
        after_dependency = self.cases.add_dependency("A", self.agent, "B")
        self.assertEqual("PLANNING", after_dependency["state"])
        self.assertNotEqual(version_before, after_dependency["scope_hash"])
        self.s.mutate("development-cases/registry/A.json", lambda x: {**x, "state": "APPROVED"})
        with self.assertRaises(ACPError):
            self.cases.expand_resources("A", self.agent, ["file:other.py"])

    def test_case_guardrail_validators(self):
        directory = Path(self.temp.name) / "manifests"
        materialize(directory)
        self.cases.create(self.agent, "A", "", case_id="A", acceptance="tests",
                          resources=["file:src/shared.py"])
        self.assertEqual("ALLOW", evaluate(self.s, directory, "GR-CAS-001",
                                           {"case_id": "A"})["result"])
        self.assertEqual("ALLOW", evaluate(self.s, directory, "GR-CAS-002",
                                           {"case_id": "A", "session_id": self.sid})["result"])
        self.assertEqual("DENY", evaluate(self.s, directory, "GR-CAS-001",
                                          {"case_id": "unknown"})["result"])
        self.cases.create(self.agent, "B", "", case_id="B", acceptance="tests",
                          resources=["dir:src"])
        self.assertEqual("DENY", evaluate(self.s, directory, "GR-CAS-006",
                                          {"case_id": "A"})["result"])


if __name__ == "__main__": unittest.main()
