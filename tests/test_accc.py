import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from acp.core import Registry, Tasks, identity
from acp.locking.lease_manager import LeaseManager
from acp.storage import ACPError, Storage
from acp.workspace.manager import WorkspaceManager
from acp.changesets.manifest import Manifests

def _lease_worker(root, resource, agent_id, queue):
    from acp.locking.lease_manager import LeaseManager
    from acp.storage import Storage, ACPError
    from pathlib import Path
    try:
        queue.put(LeaseManager(Storage(Path(root))).acquire([resource], agent_id)[0]["generation"])
    except ACPError:
        queue.put(None)

def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

class ACCCTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"; self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "test@example.invalid")
        git(self.repo, "config", "user.name", "ACCC")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "m.py").write_text("def f(x):\n    return x\n")
        (self.repo / "config" / "acp").mkdir(parents=True)
        (self.repo / "config" / "acp" / "integration.json").write_text(json.dumps({"required_checks": {"diff_check": ["git", "diff", "--check"]}}))
        git(self.repo, "add", "."); git(self.repo, "commit", "-qm", "base")
        self.s = Storage(Path(self.tmp.name) / "shared"); self.s.init()
        self.a = Registry(self.s).register(identity(), "CODEX")
        self.b = Registry(self.s).register(identity(), "CLAUDE")
        self.ta = Tasks(self.s).create(self.a["agent_id"], "a")
        self.tb = Tasks(self.s).create(self.b["agent_id"], "b")
        Tasks(self.s).claim(self.ta["task_id"], self.a["agent_id"])
        Tasks(self.s).claim(self.tb["task_id"], self.b["agent_id"])
        self.workspaces = WorkspaceManager(self.s, self.repo)

    def tearDown(self): self.tmp.cleanup()

    def test_worktrees_and_manifest(self):
        wa = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        wb = self.workspaces.create(self.b["session_id"], self.tb["task_id"])
        self.assertNotEqual(wa["path"], wb["path"])
        self.assertNotEqual(wa["branch"], wb["branch"])
        with self.assertRaises(ACPError): self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        ma = Manifests(self.s).propose(self.a["session_id"], self.ta["task_id"], wa["workspace_id"],
                                       "change f", {"files": ["src/m.py"]})
        mb = Manifests(self.s).propose(self.b["session_id"], self.tb["task_id"], wb["workspace_id"],
                                       "change g", {"files": ["src/m.py"]})
        from acp.changesets.impact_analyzer import compare
        self.assertTrue(compare(ma, [mb]))

    def test_external_branch_change_is_quarantined_without_reset(self):
        from acp.git.guardian import inspect, monitor
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        self.assertTrue(inspect(self.s, workspace["workspace_id"])["valid"])
        path = Path(workspace["path"])
        (path / "untracked.txt").write_text("preserve this")
        git(path, "switch", "--detach")
        report = monitor(self.s, workspace["workspace_id"])
        self.assertFalse(report["valid"])
        self.assertTrue((path / "untracked.txt").exists())
        self.assertEqual(self.s.read(f"workspaces/{workspace['workspace_id']}.json")["state"], "QUARANTINED")
        self.assertEqual(len(self.s.list("git/incidents")), 1)

    def test_guardrails_validate_real_branch_pin_and_fence(self):
        from acp.guardrail_registry import evaluate, materialize
        directory = Path(self.tmp.name) / ".ai/guardrails"
        materialize(directory)
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        context = {"workspace_id": workspace["workspace_id"]}
        self.assertEqual("ALLOW", evaluate(self.s, directory, "GR-GIT-001", context)["result"])
        lease = LeaseManager(self.s).acquire(["file:src/m.py"], self.a["agent_id"])[0]
        fence = lease["generation"]
        self.assertEqual("ALLOW", evaluate(self.s, directory, "GR-COL-009", {
            "resource": "file:src/m.py", "session_id": self.a["session_id"], "fence": fence})["result"])
        self.assertEqual("DENY", evaluate(self.s, directory, "GR-COL-009", {
            "resource": "file:src/m.py", "session_id": self.a["session_id"], "fence": fence - 1})["result"])
        git(Path(workspace["path"]), "switch", "--detach")
        self.assertEqual("DENY", evaluate(self.s, directory, "GR-GIT-001", context)["result"])

    def test_git_gateway_sync_is_preflight_only(self):
        from acp.git.gateway import GitGateway
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        remote = Path(self.tmp.name) / "remote.git"
        subprocess.run(["git", "clone", "--bare", "-q", str(self.repo), str(remote)], check=True)
        git(self.repo, "remote", "add", "origin", str(remote))
        before = git(Path(workspace["path"]), "rev-parse", "HEAD")
        plan = GitGateway(self.s).sync_plan(workspace["workspace_id"], self.a["session_id"], "origin")
        self.assertEqual(plan["state"], "PREFLIGHT_ONLY")
        self.assertEqual(plan["source_oid"], before)
        self.assertEqual(git(Path(workspace["path"]), "rev-parse", "HEAD"), before)
        self.assertTrue(self.s.read(f"checkpoints/{plan['checkpoint_id']}.json"))

    def test_watch_detects_external_branch_drift(self):
        import contextlib
        import io
        from acp.cli import watch
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        git(Path(workspace["path"]), "switch", "--detach")
        with contextlib.redirect_stdout(io.StringIO()):
            watch(self.s, interval=.2, duration=.25)
        self.assertEqual(self.s.read(f"workspaces/{workspace['workspace_id']}.json")["state"], "QUARANTINED")

    def test_clone_isolation(self):
        from acp.workspace.isolation import choose
        fake_other = {"principal": "uid:999", "status": "AVAILABLE"}
        self.assertEqual(choose(self.s.read(f"sessions/{self.a['session_id']}.json"), [fake_other]), "clone")
        clone = self.workspaces.create(self.a["session_id"], self.ta["task_id"],
                                       root=Path(self.tmp.name) / "clones", isolation="clone")
        self.assertEqual(clone["isolation"], "clone")
        self.assertTrue((Path(clone["path"]) / ".git").is_dir())
        self.workspaces.validate(clone["workspace_id"], self.a["session_id"])

    def test_hierarchical_lock_and_fencing(self):
        leases = LeaseManager(self.s)
        first = leases.acquire(["dir:src"], self.a["agent_id"], mode="EXCLUSIVE_WRITE")[0]
        with self.assertRaises(ACPError): leases.acquire(["file:src/m.py"], self.b["agent_id"])
        hold = next(iter(first["holders"].values()))
        leases.release("dir:src", self.a["agent_id"], hold["fence"])
        read1 = leases.acquire(["file:src/m.py"], self.a["agent_id"], mode="READ")[0]
        read2 = leases.acquire(["file:src/m.py"], self.b["agent_id"], mode="READ")[0]
        self.assertEqual(len(read2["holders"]), 2)
        from acp.locking.resource_resolver import canonical
        with self.assertRaises(ACPError): canonical("file:/etc/passwd")
        with self.assertRaises(ACPError): canonical("file:../outside")

    def test_stale_session_cannot_renew_lease(self):
        lease = LeaseManager(self.s).acquire(["file:src/m.py"], self.a["agent_id"])[0]
        fence = next(iter(lease["holders"].values()))["fence"]
        session_path = f"sessions/{self.a['session_id']}.json"
        session = self.s.read(session_path); session["heartbeat_epoch"] = 0
        self.s.replace(session_path, session)
        with self.assertRaises(ACPError): LeaseManager(self.s).renew("file:src/m.py", self.a["agent_id"], fence)

    def test_cross_process_parent_child_lock(self):
        ctx = multiprocessing.get_context("spawn")
        queue = ctx.Queue()
        workers = [ctx.Process(target=_lease_worker, args=(str(self.s.root), resource, agent, queue))
                   for resource, agent in (("dir:src", self.a["agent_id"]),
                                           ("file:src/m.py", self.b["agent_id"]))]
        for process in workers: process.start()
        for process in workers: process.join(timeout=10)
        self.assertTrue(all(process.exitcode == 0 for process in workers))
        self.assertEqual(sum(queue.get() is not None for _ in workers), 1)

    def test_optimistic_write_rejects_stale_hash(self):
        from acp.concurrency.controller import controlled_write as safe_write
        wa = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        manifest = Manifests(self.s).propose(self.a["session_id"], self.ta["task_id"], wa["workspace_id"],
                                              "change function", {"files": ["src/m.py"]})
        lease = LeaseManager(self.s).acquire(["file:src/m.py"], self.a["agent_id"])[0]
        fence = next(iter(lease["holders"].values()))["fence"]
        path = Path(wa["path"]) / "src/m.py"
        old = hashlib.sha256(path.read_bytes()).hexdigest()
        result = safe_write(self.s, wa["workspace_id"], manifest["changeset_id"], "src/m.py", old,
                            b"def f(x):\n    return x + 1\n", self.a["agent_id"], fence)
        self.assertNotEqual(result["sha256"], old)
        with self.assertRaises(ACPError):
            safe_write(self.s, wa["workspace_id"], manifest["changeset_id"], "src/m.py", old,
                       b"def f(x):\n    return 0\n", self.a["agent_id"], fence)
        self.assertEqual(path.read_bytes(), b"def f(x):\n    return x + 1\n")
        self.assertEqual(self.s.list("conflicts")[0]["state"], "ESCALATION_REQUIRED")

    def test_semantic_detector(self):
        from acp.conflicts.semantic import analyze
        base = "class C:\n    def a(self): return 1\n    def b(self): return 2\n"
        ours = "class C:\n    def a(self): return 3\n    def b(self): return 2\n"
        theirs = "class C:\n    def a(self): return 1\n    def b(self): return 4\n"
        self.assertEqual(analyze("python", base, ours, theirs)["status"], "COMPATIBLE")
        self.assertIn("C.a", analyze("python", base, ours, ours.replace("return 3", "return 5"))["conflicts"])
        self.assertIn("C.a", analyze("python", base, "class C:\n    def a(self, x): return x\n    def b(self): return 2\n",
                                      "class C:\n    def a(self, y): return y\n    def b(self): return 2\n")["conflicts"])
        self.assertEqual(analyze("typescript", base, ours, theirs)["status"], "UNKNOWN")

    def test_negotiation_requires_all_parties(self):
        from acp.core import Conflicts
        from acp.conflicts.negotiator import Negotiator
        conflict = Conflicts(self.s).create(self.a["agent_id"], "FILE", "collision",
                                            [self.a["agent_id"], self.b["agent_id"]])
        n = Negotiator(self.s)
        proposed = n.propose(conflict["conflict_id"], self.a["agent_id"], "SPLIT_RESOURCE", "separate modules")
        self.assertEqual(proposed["state"], "OPEN")
        accepted = n.accept(conflict["conflict_id"], self.b["agent_id"], 0)
        self.assertEqual(accepted["state"], "RESOLVED")

    def test_merge_queue_cas_and_target_change(self):
        from acp.core import Reviews
        from acp.integration.merge_queue import MergeQueue
        from acp.integration.test_runner import run
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "branch", "integration", base)
        wa = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        manifest = Manifests(self.s).propose(self.a["session_id"], self.ta["task_id"], wa["workspace_id"],
                                              "change function", {"files": ["src/m.py"]})
        worktree = Path(wa["path"])
        (worktree / "src/m.py").write_text("def f(x):\n    return x + 1\n")
        git(worktree, "add", "src/m.py"); git(worktree, "commit", "-qm", "change")
        source = git(worktree, "rev-parse", "HEAD")
        review = Reviews(self.s).request(self.a["agent_id"], "change", source, self.b["agent_id"])
        Reviews(self.s).submit(review["review_id"], self.b["agent_id"], "APPROVED", source)
        report = run(self.s, wa, "diff_check")
        lease = LeaseManager(self.s).acquire(["file:src/m.py"], self.a["agent_id"], ttl=3600)[0]
        fence = next(iter(lease["holders"].values()))["fence"]
        queue = MergeQueue(self.s).enqueue(manifest["changeset_id"], self.a["agent_id"], "integration",
                                          review_id=review["review_id"], tests=[report["report_id"]],
                                          fences={"file:src/m.py": fence})
        self.assertTrue(MergeQueue(self.s).validate(queue["queue_id"])["passed"])
        MergeQueue(self.s).execute(queue["queue_id"], self.a["agent_id"])
        self.assertEqual(git(self.repo, "rev-parse", "refs/heads/integration"), source)
        git(self.repo, "branch", "integration2", base)
        stale = MergeQueue(self.s).enqueue(manifest["changeset_id"], self.a["agent_id"], "integration2",
                                          review_id=review["review_id"], tests=[report["report_id"]],
                                          fences={"file:src/m.py": fence})
        git(self.repo, "update-ref", "refs/heads/integration2", source, base)
        self.assertFalse(MergeQueue(self.s).validate(stale["queue_id"])["checks"]["target_unchanged"])
        with self.assertRaises(ACPError): MergeQueue(self.s).execute(stale["queue_id"], self.a["agent_id"])

    def test_merge_queue_requires_binary_provenance_and_independent_review(self):
        from acp.consistency.generated_artifacts import GeneratedArtifacts
        from acp.core import Reviews
        from acp.integration.merge_queue import MergeQueue
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "branch", "integration", base)
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        manifest = Manifests(self.s).propose(self.a["session_id"], self.ta["task_id"],
                                              workspace["workspace_id"], "binary image",
                                              {"files": ["image.bin"]})
        worktree = Path(workspace["path"])
        (worktree / "image.bin").write_bytes(b"image\x00v1\xff")
        git(worktree, "add", "image.bin"); git(worktree, "commit", "-qm", "binary image")
        source = git(worktree, "rev-parse", "HEAD")
        queue = MergeQueue(self.s).enqueue(manifest["changeset_id"], self.a["agent_id"],
                                          "integration", fences={})
        initial = MergeQueue(self.s).validate(queue["queue_id"])
        self.assertFalse(initial["checks"]["binary_provenance"])
        GeneratedArtifacts(self.s, self.repo).record(
            self.a["session_id"], base, source, base, generator="image-tool",
            generator_version="1", owner="team-ui", parameters_sha256="a" * 64, sources=[])
        after_record = MergeQueue(self.s).validate(queue["queue_id"])
        self.assertTrue(after_record["checks"]["binary_provenance"])
        self.assertFalse(after_record["checks"]["binary_review"])
        review = Reviews(self.s).request(self.a["agent_id"], "binary image", source,
                                         self.b["agent_id"])
        Reviews(self.s).submit(review["review_id"], self.b["agent_id"], "APPROVED", source)
        self.s.mutate(f"merge-queues/{queue['queue_id']}.json",
                      lambda item: {**item, "review_id": review["review_id"]})
        self.assertTrue(MergeQueue(self.s).validate(queue["queue_id"])["checks"]["binary_review"])

    def test_binary_overwrite_accepts_verified_checkpoint_from_workspace(self):
        from acp.checkpoints.manager import Checkpoints
        from acp.consistency.generated_artifacts import GeneratedArtifacts
        (self.repo / "image.bin").write_bytes(b"image\x00v1\xff")
        git(self.repo, "add", "image.bin"); git(self.repo, "commit", "-qm", "original image")
        base = git(self.repo, "rev-parse", "HEAD")
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        checkpoint = Checkpoints(self.s).create(workspace["workspace_id"], self.a["session_id"],
                                                reason="before binary update")
        worktree = Path(workspace["path"])
        (worktree / "image.bin").write_bytes(b"image\x00v2\xff")
        git(worktree, "add", "image.bin"); git(worktree, "commit", "-qm", "updated image")
        source = git(worktree, "rev-parse", "HEAD")
        ledger = GeneratedArtifacts(self.s, self.repo)
        record = ledger.record(self.a["session_id"], base, source, base,
                               generator="image-tool", generator_version="1",
                               owner="team-ui", parameters_sha256="a" * 64,
                               sources=[], checkpoint_id=checkpoint["checkpoint_id"])
        self.assertEqual(record["record_id"],
                         ledger.validate_candidate(base, source, base, self.a["session_id"])["record_id"])

    def test_merge_queue_blocks_registered_capability_removal(self):
        from acp.consistency.capabilities import FunctionalCapabilities
        from acp.integration.merge_queue import MergeQueue
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "branch", "integration", base)
        declaration = {"apiVersion": "acp.cirp/v1", "kind": "FunctionalCapability",
                       "metadata": {"id": "public-function", "name": "Public function",
                                    "description": "Function consumed by another module",
                                    "version": "1.0.0", "owner": "team-a"},
                       "spec": {"implementation": ["src/m.py"], "contracts": ["api:public"],
                                "consumers": ["external:client"], "dependencies": [],
                                "documentation": [], "tests": [], "status": "ACTIVE"}}
        FunctionalCapabilities(self.s, self.repo).register(self.a["session_id"], declaration)
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        manifest = Manifests(self.s).propose(self.a["session_id"], self.ta["task_id"],
                                              workspace["workspace_id"], "remove function",
                                              {"files": ["src/m.py"]}, breaking=True)
        tree = Path(workspace["path"])
        git(tree, "rm", "src/m.py")
        git(tree, "commit", "-qm", "remove function")
        queue = MergeQueue(self.s).enqueue(manifest["changeset_id"], self.a["agent_id"], "integration")
        report = MergeQueue(self.s).validate(queue["queue_id"])
        self.assertFalse(report["checks"]["functional_preservation"])
        self.assertEqual("public-function", report["functional_preservation"][0]["capability_id"])

    def test_merge_queue_requires_candidate_bound_dependency_assessment(self):
        from acp.consistency.dependencies import DependencyAssessments
        from acp.integration.merge_queue import MergeQueue
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "branch", "integration", base)
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        manifest = Manifests(self.s).propose(self.a["session_id"], self.ta["task_id"],
                                              workspace["workspace_id"], "update dependency",
                                              {"files": ["requirements.txt"]})
        tree = Path(workspace["path"])
        (tree / "requirements.txt").write_text("example==1.0\n")
        git(tree, "add", "requirements.txt"); git(tree, "commit", "-qm", "add dependency")
        source = git(tree, "rev-parse", "HEAD")
        queue = MergeQueue(self.s).enqueue(manifest["changeset_id"], self.a["agent_id"], "integration")
        self.assertFalse(MergeQueue(self.s).validate(queue["queue_id"])["checks"]["dependency_governance"])
        DependencyAssessments(self.s, self.repo).record(
            self.a["session_id"], "deps-1", base, source, base, impact="LOW",
            compatibility="COMPATIBLE", direct=["example==1.0"], transitive=[],
            licenses=["manual review"], security=["manual review"], consumers=[],
            environments=["test"], tests=["synthetic test"], evidence=["synthetic review"])
        self.assertTrue(MergeQueue(self.s).validate(queue["queue_id"])["checks"]["dependency_governance"])

    def test_merge_queue_blocks_architecture_rule_violation(self):
        from acp.integration.merge_queue import MergeQueue
        rules = self.repo / ".ai/architecture/rules.json"
        rules.parent.mkdir(parents=True)
        rules.write_text(json.dumps({"apiVersion": "acp.cirp/v1", "kind": "ArchitectureFitness",
                                     "rules": [{"id": "NO-DIRECT-DB", "source_glob": "src/*.py",
                                                "forbidden_imports": ["database.direct"]}]}))
        git(self.repo, "add", ".ai/architecture/rules.json")
        git(self.repo, "commit", "-qm", "architecture policy")
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "branch", "integration", base)
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        manifest = Manifests(self.s).propose(self.a["session_id"], self.ta["task_id"],
                                              workspace["workspace_id"], "direct DB import",
                                              {"files": ["src/m.py"]})
        tree = Path(workspace["path"])
        (tree / "src/m.py").write_text("import database.direct\n")
        git(tree, "add", "src/m.py"); git(tree, "commit", "-qm", "direct DB import")
        queue = MergeQueue(self.s).enqueue(manifest["changeset_id"], self.a["agent_id"], "integration")
        report = MergeQueue(self.s).validate(queue["queue_id"])
        self.assertFalse(report["checks"]["architecture_fitness"])
        self.assertEqual("NO-DIRECT-DB", report["architecture_fitness"]["violations"][0]["rule_id"])

    def test_merge_queue_blocks_foreign_owned_resource(self):
        from acp.consistency.ownership import Ownership
        from acp.integration.merge_queue import MergeQueue
        from unittest.mock import patch
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "branch", "integration", base)
        owners = Ownership(self.s, self.repo)
        owners.propose(self.a["session_id"], "foreign-source", "file:src/m.py",
                       "uid:99999", "owned by another team")
        with patch("acp.consistency.ownership.ExecutionGate.validate", return_value={"state": "ACTIVE"}):
            owners.activate("foreign-source", self.a["session_id"], "test-token")
        from tests.support_approval import synthetic_ownership_authorization
        synthetic_ownership_authorization(self.s, self.repo, self.a["session_id"],
                                          "foreign-source", "file:src/m.py")
        workspace = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        manifest = Manifests(self.s).propose(self.a["session_id"], self.ta["task_id"],
                                              workspace["workspace_id"], "change function",
                                              {"files": ["src/m.py"]})
        tree = Path(workspace["path"])
        (tree / "src/m.py").write_text("def f(x):\n    return x + 7\n")
        git(tree, "add", "src/m.py")
        git(tree, "commit", "-qm", "modify foreign resource")
        queue = MergeQueue(self.s).enqueue(manifest["changeset_id"], self.a["agent_id"], "integration")
        report = MergeQueue(self.s).validate(queue["queue_id"])
        self.assertFalse(report["checks"]["resource_ownership"])

    def test_checkpoint_round_trip(self):
        from acp.checkpoints.manager import Checkpoints
        from acp.checkpoints.recovery import dry_run, restore
        wa = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        worktree = Path(wa["path"])
        source = worktree / "src/m.py"
        original = source.read_bytes()
        source.write_bytes(b"def f(x):\n    return x + 2\n")
        extra = worktree / "note.txt"; extra.write_text("working note")
        checkpoint = Checkpoints(self.s).create(wa["workspace_id"], self.a["session_id"], reason="before integration")
        self.assertTrue(Checkpoints(self.s).verify(checkpoint["checkpoint_id"])["valid"])
        source.write_bytes(original); extra.unlink()
        self.assertTrue(dry_run(self.s, checkpoint["checkpoint_id"], self.a["session_id"])["safe_to_restore"])
        restore(self.s, checkpoint["checkpoint_id"], self.a["session_id"])
        self.assertEqual(source.read_bytes(), b"def f(x):\n    return x + 2\n")
        self.assertEqual(extra.read_text(), "working note")

    def test_git_hook_requires_declared_staged_file_and_lease(self):
        from acp.git.hook_guard import check
        wa = self.workspaces.create(self.a["session_id"], self.ta["task_id"])
        worktree = Path(wa["path"])
        (worktree / "src/m.py").write_text("def f(x): return x + 9\n")
        git(worktree, "add", "src/m.py")
        with self.assertRaises(ACPError): check(self.s, self.a["session_id"], "pre-commit", worktree)
        Manifests(self.s).propose(self.a["session_id"], self.ta["task_id"], wa["workspace_id"],
                                  "change f", {"files": ["src/m.py"]})
        with self.assertRaises(ACPError): check(self.s, self.a["session_id"], "pre-commit", worktree)
        LeaseManager(self.s).acquire(["file:src/m.py"], self.a["agent_id"])
        self.assertTrue(check(self.s, self.a["session_id"], "pre-commit", worktree)["allowed"])

if __name__ == "__main__": unittest.main()
