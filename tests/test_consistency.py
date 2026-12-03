import json
import multiprocessing
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from acp.consistency.vector import ProjectStateVector
from acp.consistency.reconciliation import reconcile
from acp.consistency.preflight import run as preflight
from acp.core import identity
from acp.sessions.lifecycle import create as create_session
from acp.consistency.namespaces import Namespaces
from acp.consistency.external_operations import ExternalOperations
from acp.consistency.policy_epoch import PolicyEpoch
from acp.consistency.health import inspect as control_health
from acp.consistency.dependency_graph import GlobalDependencyGraph
from acp.consistency.capabilities import FunctionalCapabilities
from acp.consistency.ownership import Ownership
from acp.consistency.database import DatabaseChanges, object_id
from acp.consistency.dependencies import DependencyAssessments
from acp.consistency.environment import capture as capture_environment, compare as compare_environment
from acp.consistency.plan_ledger import PlanLedger
from acp.consistency.architecture import evaluate_candidate as architecture_check
from acp.consistency.semantic_alignment import SemanticAlignment
from acp.consistency.generated_artifacts import GeneratedArtifacts, binary_files
from acp.artifacts.manifest import build as artifact_manifest
from acp.sessions.bootstrap import start as start_session
from acp.storage import ACPError, Storage
from tests.support_approval import synthetic_ownership_authorization


def _reserve_worker(root, session_id, barrier, out):
    barrier.wait()
    try:
        result = Namespaces(Storage(Path(root))).reserve("apex.page", "101", session_id)
        out.put(result["session_id"])
    except ACPError as exc:
        out.put(str(exc))


def _database_worker(root, agent_type, change_id, barrier, out):
    state = Storage(Path(root))
    session_id = start_session(state, agent_type, project="P")["session_id"]
    barrier.wait()
    try:
        DatabaseChanges(state).register(session_id, change_id, **_database_plan())
        out.put("registered")
    except ACPError as exc:
        out.put(str(exc))


def _capability(cid, name, source, description="Posts invoice to ledger"):
    return {"apiVersion": "acp.cirp/v1", "kind": "FunctionalCapability",
            "metadata": {"id": cid, "name": name, "description": description,
                         "version": "1.0.0", "owner": "team-finance"},
            "spec": {"implementation": [source], "contracts": ["api:invoice"],
                     "consumers": ["external:billing"], "dependencies": [],
                     "documentation": [], "tests": [], "status": "ACTIVE"}}


def _database_plan(**updates):
    plan = {"engine": "ORACLE", "environment": "dev", "instance": "db1",
            "schema": "APP", "object_type": "PACKAGE", "name": "PKG_INVOICE",
            "proposed_change": "add procedure", "initial_state": "valid package",
            "sequence": 1, "preconditions": ["package compiles"],
            "postconditions": ["package valid"], "dependencies": [],
            "compatibility": "EXPAND_MIGRATE_CONTRACT", "tests": ["utPLSQL"],
            "recovery": "restore prior package source"}
    plan.update(updates)
    return plan


class ConsistencyVectorTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name) / "repo"; self.repo.mkdir()
        def git(*args):
            return subprocess.run(["git", *args], cwd=self.repo, check=True,
                                  capture_output=True, text=True).stdout.strip()
        self.git = git
        git("init", "-q")
        git("config", "user.email", "test@example.invalid")
        git("config", "user.name", "Test")
        (self.repo / "src").mkdir()
        (self.repo / "src/a.py").write_text("a = 1\n")
        (self.repo / "src/b.py").write_text("b = 1\n")
        (self.repo / "config/acp").mkdir(parents=True)
        (self.repo / "config/acp/project.json").write_text(json.dumps({"version": 1}))
        git("add", "."); git("commit", "-qm", "base")
        self.s = Storage(Path(self.temp.name) / "state"); self.s.init()
        self.plane = ProjectStateVector(self.s, self.repo)

    def tearDown(self): self.temp.cleanup()

    def test_semantic_alignment_flags_material_difference_and_stale_baseline(self):
        first = create_session(self.s, "CODEX", project="P")["session_id"]
        second = create_session(self.s, "CLAUDE", project="P")["session_id"]
        claims = {"requirements": ["R1"], "actors": ["customer"],
                  "behaviors": ["show balance"], "assumptions": [],
                  "constraints": [], "acceptance_criteria": ["balance visible"],
                  "questions": [], "dependencies": [], "decisions": []}
        alignment = SemanticAlignment(self.s)
        alignment.submit(first, "R1", "a" * 64, claims)
        alignment.submit(second, "R1", "a" * 64, claims)
        self.assertEqual("ALIGNED_STRUCTURALLY", alignment.compare(first, "R1")["status"])
        updated = {**claims, "behaviors": ["hide balance"]}
        alignment.submit(second, "R1", "a" * 64, updated)
        result = alignment.compare(first, "R1")
        self.assertEqual("REVIEW_REQUIRED", result["status"])
        self.assertIn("behaviors", result["differences"][0]["fields"])
        conflict = alignment.reconcile(first, "R1")
        self.assertEqual(conflict["conflict_id"], alignment.reconcile(first, "R1")["conflict_id"])
        self.assertEqual(1, len(self.s.list("consistency/semantic-conflicts")))
        alignment.submit(second, "R1", "b" * 64, claims)
        result = alignment.compare(first, "R1")
        self.assertIn("requirements_sha256", result["differences"][0]["fields"])

    def test_semantic_alignment_rejects_invalid_claims_and_tampering(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        alignment = SemanticAlignment(self.s)
        claims = {"requirements": ["R1"], "actors": [], "behaviors": ["show balance"],
                  "assumptions": [], "constraints": [], "acceptance_criteria": ["visible"],
                  "questions": [], "dependencies": [], "decisions": []}
        with self.assertRaises(ACPError):
            alignment.submit(sid, "R1", "bad", claims)
        with self.assertRaises(ACPError):
            alignment.submit(sid, "R1", "a" * 64, {**claims, "behaviors": []})
        record = alignment.submit(sid, "R1", "a" * 64, claims)
        path = f"consistency/interpretations/{record['interpretation_id']}.json"
        self.s.mutate(path, lambda item: {**item, "requirements_sha256": "b" * 64})
        with self.assertRaises(ACPError): alignment.compare(sid, "R1")

    def test_binary_candidate_requires_provenance_and_exact_git_inputs(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        base = self.git("rev-parse", "HEAD")
        (self.repo / "image.bin").write_bytes(b"image\x00v1\xff")
        self.git("add", "image.bin"); self.git("commit", "-qm", "binary candidate")
        source = self.git("rev-parse", "HEAD")
        ledger = GeneratedArtifacts(self.s, self.repo)
        self.assertIn("image.bin", binary_files(self.repo, base, source))
        self.assertFalse(ledger.validate_candidate(base, source, base, sid)["passed"])
        record = ledger.record(sid, base, source, base, generator="image-tool",
                               generator_version="1.0.0", owner="team-ui",
                               parameters_sha256="a" * 64, sources=["src/a.py"])
        self.assertEqual(record["record_id"], ledger.validate_candidate(base, source, base, sid)["record_id"])
        self.assertFalse(ledger.validate_candidate(base, source, source, sid)["passed"])
        path = f"consistency/generated-artifacts/{record['record_id']}.json"
        self.s.mutate(path, lambda item: {**item, "sources": {"src/a.py": "b" * 64}})
        self.assertFalse(ledger.validate_candidate(base, source, base, sid)["passed"])

    def test_binary_overwrite_requires_verified_prior_checkpoint(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        (self.repo / "image.bin").write_bytes(b"image\x00v1\xff")
        self.git("add", "image.bin"); self.git("commit", "-qm", "first binary")
        base = self.git("rev-parse", "HEAD")
        (self.repo / "image.bin").write_bytes(b"image\x00v2\xff")
        self.git("add", "image.bin"); self.git("commit", "-qm", "modify binary")
        source = self.git("rev-parse", "HEAD")
        with self.assertRaises(ACPError):
            GeneratedArtifacts(self.s, self.repo).record(
                sid, base, source, base, generator="image-tool", generator_version="1.0.0",
                owner="team-ui", parameters_sha256="a" * 64, sources=[])

    def test_selective_invalidation_and_policy_epoch(self):
        saved = self.plane.capture(dependencies=["file:src/a.py", "policy:core"])
        self.assertEqual("CURRENT", self.plane.compare(saved["vector_id"])["status"])
        (self.repo / "src/b.py").write_text("b = 2\n")
        report = self.plane.compare(saved["vector_id"])
        self.assertEqual("CURRENT", report["status"])
        self.assertTrue(report["project_changed"])
        (self.repo / "src/a.py").write_text("a = 2\n")
        self.assertEqual("INVALIDATED", self.plane.compare(saved["vector_id"])["status"])
        (self.repo / "src/a.py").write_text("a = 1\n")
        (self.repo / "config/acp/project.json").write_text(json.dumps({"version": 2}))
        report = self.plane.compare(saved["vector_id"])
        self.assertIn("policy:core", report["affected"])
        self.assertEqual("INVALIDATED", report["status"])

    def test_git_ref_change_invalidates_only_pinned_branch(self):
        self.git("branch", "feature/OT-41")
        self.git("branch", "feature/OT-42")
        saved = self.plane.capture(dependencies=["git:refs/heads/feature/OT-41"])
        self.git("switch", "feature/OT-42")
        (self.repo / "src/b.py").write_text("b = 3\n")
        self.git("add", "."); self.git("commit", "-qm", "unrelated")
        self.assertEqual("CURRENT", self.plane.compare(saved["vector_id"])["status"])
        self.git("switch", "feature/OT-41")
        (self.repo / "src/a.py").write_text("a = 3\n")
        self.git("add", "."); self.git("commit", "-qm", "related")
        self.assertEqual("INVALIDATED", self.plane.compare(saved["vector_id"])["status"])

    def test_missing_dependency_fails_closed(self):
        with self.assertRaises(ACPError):
            self.plane.capture(dependencies=["file:../escape"])

    def test_symlinked_policy_fails_closed(self):
        source = self.repo / "config/acp/project.json"
        source.unlink()
        source.symlink_to(self.repo / "src/a.py")
        with self.assertRaises(ACPError):
            self.plane.capture(dependencies=["policy:core"])

    def test_authority_change_invalidates_security_context(self):
        saved = self.plane.capture(dependencies=["policy:authority"])
        self.s.publish("governance/delegations/d1.json", {"delegation_id": "d1", "state": "REVOKED"})
        report = self.plane.compare(saved["vector_id"])
        self.assertEqual("INVALIDATED", report["status"])
        self.assertEqual(["policy:authority"], report["affected"])

    def test_policy_epoch_changes_and_revokes_old_generation(self):
        epochs = PolicyEpoch(self.s, self.repo)
        first = epochs.current()
        self.assertEqual(first, epochs.validate(first["epoch"], first["sha256"]))
        (self.repo / "config/acp/project.json").write_text(json.dumps({"version": 2}))
        second = epochs.current()
        self.assertEqual(first["epoch"] + 1, second["epoch"])
        with self.assertRaises(ACPError): epochs.validate(first["epoch"])
        self.assertEqual(second, epochs.validate(second["epoch"]))
        self.assertEqual(first, self.s.read(f"consistency/policy-epochs/{first['epoch']}.json"))

    def test_policy_epoch_rejects_unverifiable_policy(self):
        source = self.repo / "config/acp/project.json"
        source.unlink()
        source.symlink_to(self.repo / "src/a.py")
        with self.assertRaises(ACPError): PolicyEpoch(self.s, self.repo).current()

    def test_policy_epoch_recovers_interrupted_pointer_update(self):
        epochs = PolicyEpoch(self.s, self.repo)
        first = epochs.current()
        (self.repo / "config/acp/project.json").write_text(json.dumps({"version": 3}))
        second = epochs.current()
        self.s.replace("consistency/policy-epoch.json", first)
        recovered = epochs.current()
        self.assertEqual(second, recovered)
        self.assertEqual(second, self.s.read("consistency/policy-epoch.json"))

    def test_project_watcher_notifies_only_affected_workspace(self):
        first = self.plane.capture(dependencies=["file:src/a.py"])
        second = self.plane.capture(dependencies=["file:src/b.py"])
        self.s.publish("sessions/s1.json", {"session_id": "s1", "principal": identity()})
        for wid, vector in (("w1", first), ("w2", second)):
            self.s.publish(f"workspaces/{wid}.json", {"workspace_id": wid, "session_id": "s1",
                           "task_id": wid, "source_repo": str(self.repo),
                           "context_vector_id": vector["vector_id"], "state": "ACTIVE"})
        (self.repo / "src/a.py").write_text("a = 2\n")
        from acp.watcher.service import Supervisor
        result = Supervisor(self.s, scope="project").tick()
        self.assertEqual(1, result["context_incidents"]["created"])
        self.assertEqual("w1", self.s.list("consistency/incidents")[0]["workspace_id"])
        self.assertEqual(0, reconcile(self.s)["created"])

    def test_preflight_reports_missing_controls_fail_closed(self):
        session = create_session(self.s, "CODEX", project="P")
        sid = session["session_id"]
        self.assertTrue(preflight(self.s, sid, "QG-PREFLIGHT")["passed"])
        change = preflight(self.s, sid, "QG-CHANGE")
        self.assertFalse(change["passed"])
        self.assertTrue(change["failed"])
        runtime = preflight(self.s, sid, "QG-RUNTIME")
        self.assertFalse(runtime["passed"])
        self.assertTrue(runtime["unverifiable"])

    def test_control_plane_health_requires_live_watcher(self):
        self.assertEqual("COORDINATION_LOST", control_health(self.s)["state"])
        self.s.publish("watchers/project.json", {"state": "RUNNING", "heartbeat_epoch": time.time(),
                       "host": socket.gethostname(), "pid": os.getpid()})
        self.assertEqual("HEALTHY", control_health(self.s)["state"])
        self.s.mutate("watchers/project.json", lambda x: {**x, "heartbeat_epoch": time.time() - 1000})
        self.assertEqual("COORDINATION_LOST", control_health(self.s)["state"])
        session = create_session(self.s, "CODEX", project="P")
        report = preflight(self.s, session["session_id"], "QG-CHANGE")
        self.assertTrue(any(x["control"] == "control_plane" for x in report["failed"]))

    def test_global_dependency_impact_direct_and_transitive(self):
        (self.repo / "src/b.py").write_text("import src.a\n")
        self.git("add", "src/b.py")
        graph = GlobalDependencyGraph(self.s, self.repo)
        saved = graph.build([{"consumer": "case:OT-12", "dependency": "file:src/b.py"},
                             {"consumer": "external:billing", "dependency": "case:OT-12"}])
        report = graph.impact(saved["graph_id"], "file:src/a.py")
        self.assertEqual(["file:src/b.py"], report["direct"])
        self.assertEqual({"file:src/b.py", "case:OT-12", "external:billing"},
                         {x["resource"] for x in report["affected"]})
        self.assertEqual(["file:src/b.py"],
                         [x["resource"] for x in graph.impact(saved["graph_id"],
                          "file:src/a.py", transitive=False)["affected"]])

    def test_global_dependency_rejects_path_traversal(self):
        graph = GlobalDependencyGraph(self.s, self.repo)
        with self.assertRaises(ACPError):
            graph.build([{"consumer": "case:OT-1", "dependency": "file:../secret"}])

    def test_global_dependency_marks_symlinked_source_unverified(self):
        source = self.repo / "src/b.py"
        source.unlink()
        source.symlink_to(self.repo / "src/a.py")
        saved = GlobalDependencyGraph(self.s, self.repo).build()
        self.assertIn("src/b.py", saved["unverified_files"])

    def test_capability_registry_deduplication_and_source_drift(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        registry = FunctionalCapabilities(self.s, self.repo)
        first = registry.register(sid, _capability("invoice-post", "Invoice posting", "src/a.py"))
        self.assertEqual("invoice-post", first["capability_id"])
        with self.assertRaises(ACPError):
            registry.register(sid, _capability("invoice-copy", "Invoice posting", "src/b.py"))
        second = registry.register(sid, _capability("invoice-process", "Invoice processing", "src/b.py"))
        self.assertIn("invoice-post", second["possible_equivalents"])
        (self.repo / "src/a.py").write_text("changed = True\n")
        self.assertEqual(["src/a.py"], registry.inspect("invoice-post")["source_drift"])

    def test_capability_removal_requires_review(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        registry = FunctionalCapabilities(self.s, self.repo)
        registry.register(sid, _capability("invoice-post", "Invoice posting", "src/a.py"))
        base = self.git("rev-parse", "HEAD")
        self.git("rm", "src/a.py")
        self.git("commit", "-qm", "remove public capability")
        candidate = self.git("rev-parse", "HEAD")
        findings = registry.protected_removals(base, candidate)
        self.assertEqual("REQUIRE_REVIEW", findings[0]["result"])
        self.assertEqual(["external:billing"], findings[0]["consumers"])

    def test_capability_source_symlink_is_rejected(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        (self.repo / "src/a.py").unlink()
        (self.repo / "src/a.py").symlink_to(self.repo / "src/b.py")
        with self.assertRaises(ACPError):
            FunctionalCapabilities(self.s, self.repo).register(
                sid, _capability("invoice-post", "Invoice posting", "src/a.py"))

    def test_capability_rename_requires_review(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        registry = FunctionalCapabilities(self.s, self.repo)
        registry.register(sid, _capability("invoice-post", "Invoice posting", "src/a.py"))
        base = self.git("rev-parse", "HEAD")
        self.git("mv", "src/a.py", "src/renamed.py")
        self.git("commit", "-qm", "rename capability")
        findings = registry.protected_removals(base, self.git("rev-parse", "HEAD"))
        self.assertEqual(["src/a.py"], findings[0]["files"])

    def test_capability_manifest_tamper_fails_closed(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        registry = FunctionalCapabilities(self.s, self.repo)
        registry.register(sid, _capability("invoice-post", "Invoice posting", "src/a.py"))
        path = self.repo / ".ai/capabilities/invoice-post.json"
        path.write_text(path.read_text().replace("external:billing", "external:unknown"))
        with self.assertRaises(ACPError): registry.inspect("invoice-post")

    def test_ownership_requires_approval_and_blocks_other_principal(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        owners = Ownership(self.s, self.repo)
        proposed = owners.propose(sid, "payments-owner", "dir:src", "uid:99999", "team owner")
        self.assertEqual("NOT_APPLICABLE", owners.check(sid, "file:src/a.py")["result"])
        with self.assertRaises(ACPError): owners.activate("payments-owner", sid, "fake-token")
        with patch("acp.consistency.ownership.ExecutionGate.validate", return_value={"state": "ACTIVE"}):
            owners.activate("payments-owner", sid, "test-token")
        synthetic_ownership_authorization(self.s, self.repo, sid, "payments-owner", "dir:src")
        with self.assertRaises(ACPError): owners.check(sid, "file:src/a.py")
        self.s.mutate("approvals/requests/request-payments-owner.json",
                      lambda x: {**x, "state": "REVOKED"})
        with self.assertRaisesRegex(ACPError, "activation cannot be verified"):
            owners.check(sid, "file:src/a.py")
        self.s.mutate("approvals/requests/request-payments-owner.json",
                      lambda x: {**x, "state": "APPROVED"})
        self.s.mutate("execution/authorizations/test-token.json",
                      lambda x: {**x, "state": "REVOKED"})
        with self.assertRaisesRegex(ACPError, "activation cannot be verified"):
            owners.check(sid, "file:src/a.py")
        with self.assertRaises(ACPError):
            owners.propose(sid, "overlap", "file:src/a.py", identity(), "overlapping")
        self.assertEqual("ACTIVE", owners.inspect(proposed["owner_id"])["state"])

    def test_ownership_manifest_tamper_fails_closed(self):
        sid = create_session(self.s, "CODEX", project="P")["session_id"]
        owners = Ownership(self.s, self.repo)
        owners.propose(sid, "owner-a", "file:src/a.py", identity(), "source owner")
        with patch("acp.consistency.ownership.ExecutionGate.validate", return_value={"state": "ACTIVE"}):
            owners.activate("owner-a", sid, "test-token")
        synthetic_ownership_authorization(self.s, self.repo, sid, "owner-a", "file:src/a.py")
        path = self.repo / ".ai/ownership/owner-a.json"
        path.write_text(path.read_text().replace("src/a.py", "src/b.py"))
        with self.assertRaises(ACPError): owners.check(sid, "file:src/a.py")

    def test_database_change_orders_concurrent_migrations(self):
        first = start_session(self.s, "CODEX", project="P")["session_id"]
        second = start_session(self.s, "CLAUDE", project="P")["session_id"]
        db = DatabaseChanges(self.s)
        a = db.register(first, "M1", **_database_plan())
        self.assertEqual("PROPOSED", a["state"])
        with self.assertRaisesRegex(ACPError, "lack explicit ordering"):
            db.register(second, "M2", **_database_plan(sequence=2))
        b = db.register(second, "M2", **_database_plan(sequence=2, dependencies=["M1"]))
        self.assertEqual("WAITING_DEPENDENCY", b["state"])
        with self.assertRaisesRegex(ACPError, "dependency pending"):
            db.reserve("M2", second)

    def test_database_change_requires_confirmed_external_evidence(self):
        sid = start_session(self.s, "CODEX", project="P")["session_id"]
        db = DatabaseChanges(self.s)
        record = db.register(sid, "M1", **_database_plan())
        reserved = db.reserve("M1", sid)
        with self.assertRaises(ACPError):
            db.mark_applied("M1", sid, fence=reserved["fence"], ledger_key="m1")
        ledger = ExternalOperations(self.s)
        ledger.prepare(sid, operation="database_migration", target=record["object_id"],
                       request={"script_hash": "synthetic"}, idempotency_key="m1",
                       authorization_id="synthetic-token")
        with patch("acp.execution.gate.ExecutionGate.validate", return_value={"state": "ACTIVE"}):
            ledger.begin("m1", sid)
        ledger.unknown("m1", sid, reason="simulated timeout")
        with self.assertRaises(ACPError):
            db.mark_applied("M1", sid, fence=reserved["fence"], ledger_key="m1")
        # A distinct synthetic operation is used after the unknown result is
        # reconciled; this test never performs database DDL.
        ledger.reconcile("m1", sid, result={"observed": "not applied"},
                         evidence=["synthetic database probe"])
        ledger.prepare(sid, operation="database_migration", target=record["object_id"],
                       request={"script_hash": "synthetic"}, idempotency_key="m1-second",
                       authorization_id="synthetic-token")
        with patch("acp.execution.gate.ExecutionGate.validate", return_value={"state": "ACTIVE"}):
            ledger.begin("m1-second", sid)
        ledger.finish("m1-second", sid, result={"applied": True}, confirmed=True,
                      evidence=["synthetic migration result"])
        self.assertEqual("APPLIED", db.mark_applied("M1", sid, fence=reserved["fence"],
                         ledger_key="m1-second")["state"])
        from acp.locking.lease_manager import LeaseManager
        self.assertEqual({}, LeaseManager(self.s).status(record["object_id"])["holders"])

    def test_database_object_identity_rejects_unsafe_names(self):
        with self.assertRaises(ACPError):
            object_id("oracle", "prod", "db1", "APP", "TABLE", "../../SECRET")

    def test_database_change_collision_across_processes(self):
        ctx = multiprocessing.get_context("spawn")
        barrier, out = ctx.Barrier(2), ctx.Queue()
        processes = [ctx.Process(target=_database_worker,
                     args=(str(self.s.root), provider, change, barrier, out))
                     for provider, change in (("CODEX", "M1"), ("CLAUDE", "M2"))]
        for process in processes: process.start()
        for process in processes: process.join(12)
        self.assertTrue(all(process.exitcode == 0 for process in processes))
        outcomes = [out.get(timeout=2) for _ in processes]
        self.assertEqual(1, outcomes.count("registered"))
        self.assertEqual(1, sum("lack explicit ordering" in x for x in outcomes))

    def test_atomic_namespace_reservation_across_processes(self):
        a = create_session(self.s, "CODEX", project="P")
        b = create_session(self.s, "CLAUDE", project="P")
        ctx = multiprocessing.get_context("spawn")
        barrier, out = ctx.Barrier(2), ctx.Queue()
        processes = [ctx.Process(target=_reserve_worker,
                     args=(str(self.s.root), item["session_id"], barrier, out)) for item in (a, b)]
        for process in processes: process.start()
        for process in processes: process.join(10)
        self.assertTrue(all(process.exitcode == 0 for process in processes))
        outcomes = [out.get(timeout=2) for _ in processes]
        self.assertEqual(1, sum(x in (a["session_id"], b["session_id"]) for x in outcomes))
        self.assertEqual(1, sum("reserved" in x for x in outcomes))
        winner = Namespaces(self.s).inspect("APEX.PAGE", "101")
        self.assertIn(winner["session_id"], (a["session_id"], b["session_id"]))

    def test_expired_namespace_fence_cannot_publish(self):
        a = create_session(self.s, "CODEX", project="P")
        b = create_session(self.s, "CLAUDE", project="P")
        names = Namespaces(self.s)
        first = names.reserve("migration", "M1", a["session_id"])
        key = Namespaces._key("migration", "M1")
        self.s.mutate(f"consistency/namespaces/{key}.json",
                      lambda x: {**x, "expires_epoch": 0})
        second = names.reserve("MIGRATION", "m1", b["session_id"])
        self.assertGreater(second["fence"], first["fence"])
        with self.assertRaises(ACPError):
            names.mark_used("migration", "M1", a["session_id"], first["fence"], "migration.sql")
        names.mark_used("migration", "M1", b["session_id"], second["fence"], "migration.sql")
        with self.assertRaises(ACPError): names.reserve("migration", "M1", a["session_id"])

    def test_external_operation_unknown_outcome_blocks_retry(self):
        session = create_session(self.s, "CODEX", project="P")
        sid = session["session_id"]
        ledger = ExternalOperations(self.s)
        arguments = dict(operation="deploy", target="synthetic", request={"version": 1},
                         idempotency_key="deploy-1", authorization_id="test-authorization")
        first = ledger.prepare(sid, **arguments)
        self.assertEqual(first["operation_id"], ledger.prepare(sid, **arguments)["operation_id"])
        with self.assertRaises(ACPError):
            ledger.prepare(sid, **{**arguments, "request": {"version": 2}})
        with self.assertRaises(ACPError): ledger.begin("deploy-1", sid)
        with patch("acp.execution.gate.ExecutionGate.validate", return_value={"state": "ACTIVE"}):
            self.assertEqual("EXECUTING", ledger.begin("deploy-1", sid)["state"])
        self.assertEqual("UNKNOWN_OUTCOME", ledger.unknown("deploy-1", sid, reason="timeout")["state"])
        with self.assertRaises(ACPError): ledger.begin("deploy-1", sid)
        self.s.mutate(f"sessions/{sid}.json", lambda x: {**x, "runtime": {**x["runtime"], "instance_id": "new-runtime"}})
        self.assertEqual("RECONCILED", ledger.reconcile("deploy-1", sid,
                         result={"observed": "completed"}, evidence=["synthetic-check"])["state"])
        with self.assertRaises(ACPError): ledger.begin("deploy-1", sid)

    def test_external_operation_requires_evidence(self):
        session = create_session(self.s, "CODEX", project="P")
        sid = session["session_id"]
        ledger = ExternalOperations(self.s)
        ledger.prepare(sid, operation="migration", target="synthetic",
                       request={"script": "m1"}, idempotency_key="m1", authorization_id="test")
        with patch("acp.execution.gate.ExecutionGate.validate", return_value={"state": "ACTIVE"}):
            ledger.begin("m1", sid)
        with self.assertRaises(ACPError):
            ledger.finish("m1", sid, result={"ok": True}, confirmed=True, evidence=[])
        self.assertEqual("CONFIRMED", ledger.finish("m1", sid, result={"ok": True},
                         confirmed=True, evidence=["synthetic-check"])["state"])

    def test_dependency_assessment_is_bound_to_candidate_and_target(self):
        session = create_session(self.s, "CODEX", project="P")
        base = self.git("rev-parse", "HEAD")
        (self.repo / "requirements.txt").write_text("example==1.0\n")
        self.git("add", "requirements.txt"); self.git("commit", "-qm", "dependency")
        source = self.git("rev-parse", "HEAD")
        registry = DependencyAssessments(self.s, self.repo)
        self.assertFalse(registry.validate_candidate(base, source, base, session["session_id"])["passed"])
        fields = dict(impact="LOW", compatibility="COMPATIBLE", direct=["example==1.0"],
                      transitive=[], licenses=["license review pending"], security=["scan pending"],
                      consumers=["src/a.py"], environments=["test"], tests=["synthetic test"],
                      evidence=["synthetic assessment"])
        registry.record(session["session_id"], "D1", base, source, base, **fields)
        self.assertTrue(registry.validate_candidate(base, source, base, session["session_id"])["passed"])
        (self.repo / "src/b.py").write_text("b = 2\n")
        self.git("add", "src/b.py"); self.git("commit", "-qm", "target moved")
        moved = self.git("rev-parse", "HEAD")
        self.assertFalse(registry.validate_candidate(base, source, moved, session["session_id"])["passed"])

    def test_dependency_assessment_unknown_fails_closed(self):
        session = create_session(self.s, "CODEX", project="P")
        base = self.git("rev-parse", "HEAD")
        (self.repo / "pyproject.toml").write_text("[project]\nname='synthetic'\n")
        self.git("add", "pyproject.toml"); self.git("commit", "-qm", "manifest")
        source = self.git("rev-parse", "HEAD")
        registry = DependencyAssessments(self.s, self.repo)
        registry.record(session["session_id"], "D1", base, source, base, impact="UNKNOWN",
                        compatibility="UNKNOWN", direct=[], transitive=[], licenses=[],
                        security=[], consumers=[], environments=[], tests=[], evidence=[])
        self.assertFalse(registry.validate_candidate(base, source, base, session["session_id"])["passed"])

    def test_environment_fingerprint_detects_dependency_and_contract_drift(self):
        first = capture_environment(self.repo)
        self.assertTrue(compare_environment(first, self.repo)["matches"])
        (self.repo / "requirements.txt").write_text("example==1.0\n")
        self.assertFalse(compare_environment(first, self.repo)["matches"])
        second = capture_environment(self.repo)
        contract = self.repo / ".ai/environments/default.json"
        contract.parent.mkdir(parents=True)
        contract.write_text(json.dumps({"apiVersion": "acp.cirp/v1", "kind": "EnvironmentContract",
                                        "spec": {"browsers": {"chromium": "declared-123"},
                                                 "variables": ["ACP_TEST_FINGERPRINT"]}}))
        self.assertFalse(compare_environment(second, self.repo)["matches"])
        with patch.dict(os.environ, {"ACP_TEST_FINGERPRINT": "sensitive-value"}):
            third = capture_environment(self.repo)
            self.assertNotIn("sensitive-value", json.dumps(third))
            self.assertTrue(compare_environment(third, self.repo)["matches"])
        self.assertFalse(compare_environment(third, self.repo)["matches"])

    def test_environment_contract_rejects_unbounded_variable_capture(self):
        contract = self.repo / ".ai/environments/default.json"
        contract.parent.mkdir(parents=True)
        contract.write_text(json.dumps({"apiVersion": "acp.cirp/v1", "kind": "EnvironmentContract",
                                        "spec": {"variables": ["BAD-NAME"]}}))
        with self.assertRaises(ACPError): capture_environment(self.repo)

    def test_plan_ledger_blocks_unverified_and_stale_steps(self):
        executor = create_session(self.s, "CODEX", project="P")
        reviewer = create_session(self.s, "CLAUDE", project="P")
        case_id, task_id, artifact_id = "OT-4", "task-4", "plan-4"
        steps = [{"id": "S1", "phase": "build", "description": "Implement change",
                  "task_id": task_id, "dependencies": [], "acceptance": "tests pass",
                  "deliverables": ["src/a.py"]}]
        plan = {"apiVersion": "acp.cirp/v1", "kind": "ImplementationPlan", "steps": steps}
        (self.repo / "plan.json").write_text(json.dumps(plan))
        manifest = artifact_manifest(self.repo, ["plan.json"])
        self.s.publish(f"artifacts/registry/{artifact_id}.json",
                       {"artifact_id": artifact_id, "artifact_type": "IMPLEMENTATION_PLAN",
                        "root": str(self.repo), "manifest": manifest, "sha256": manifest["sha256"],
                        "version": 1})
        self.s.publish(f"development-cases/registry/{case_id}.json",
                       {"case_id": case_id, "project": "P", "plan_ref": artifact_id,
                        "coordinator_principal": identity(), "scope_hash": "synthetic-scope",
                        "openspec_ref": None, "members": {
                            identity(): {"roles": ["developer"]}, "uid:99999": {"roles": ["developer"]}}})
        self.s.publish(f"tasks/registry/{task_id}.json",
                       {"task_id": task_id, "case_id": case_id, "project": "P",
                        "owner_session": executor["session_id"], "state": "IN_PROGRESS",
                        "results": [], "revision": 0})
        ledger = PlanLedger(self.s)
        with patch("acp.development_cases.manager.Cases.approval_valid", return_value=True):
            with self.assertRaises(ACPError):
                ledger.register(case_id, executor["session_id"], [{**steps[0], "description": "altered"}])
            ledger.register(case_id, executor["session_id"], steps)
            with self.assertRaises(ACPError): ledger.mark_implemented(case_id, "S1", executor["session_id"])
            self.s.mutate(f"tasks/registry/{task_id}.json",
                          lambda task: {**task, "state": "UNDER_REVIEW",
                                        "results": [{"declared": {"evidence": ["synthetic test"],
                                                                  "deliverables": ["src/a.py"]},
                                                     "verified": False}]})
            ledger.mark_implemented(case_id, "S1", executor["session_id"])
            self.assertFalse(ledger.status(case_id, executor["session_id"])["complete"])
            with self.assertRaises(ACPError): ledger.verify(case_id, "S1", executor["session_id"])
            self.s.mutate(f"tasks/registry/{task_id}.json",
                          lambda task: {**task, "state": "VERIFIED",
                                        "results": [{**task["results"][0], "verified": True}]})
            self.s.mutate(f"sessions/{reviewer['session_id']}.json",
                          lambda session: {**session, "principal": "uid:99999"})
            with patch("acp.consistency.plan_ledger.identity", return_value="uid:99999"), \
                 patch("acp.development_cases.manager.identity", return_value="uid:99999"):
                ledger.verify(case_id, "S1", reviewer["session_id"])
            self.assertTrue(ledger.status(case_id, executor["session_id"])["complete"])
            self.s.mutate(f"tasks/registry/{task_id}.json",
                          lambda task: {**task, "state": "CORRECTION_REQUIRED"})
            self.assertFalse(ledger.status(case_id, executor["session_id"])["complete"])

    def test_plan_ledger_rejects_cyclic_dependencies(self):
        first = {"id": "A", "phase": "build", "description": "first", "task_id": "T1",
                 "dependencies": ["B"], "acceptance": "done", "deliverables": ["a"]}
        second = {"id": "B", "phase": "build", "description": "second", "task_id": "T2",
                  "dependencies": ["A"], "acceptance": "done", "deliverables": ["b"]}
        with self.assertRaises(ACPError): PlanLedger._steps([first, second])

    def test_architecture_fitness_blocks_forbidden_import_and_syntax_drift(self):
        rules = self.repo / ".ai/architecture/rules.json"
        rules.parent.mkdir(parents=True)
        rules.write_text(json.dumps({"apiVersion": "acp.cirp/v1", "kind": "ArchitectureFitness",
                                     "rules": [{"id": "API-DB", "source_glob": "src/*.py",
                                                "forbidden_imports": ["acp.database"]}]}))
        self.git("add", ".ai/architecture/rules.json"); self.git("commit", "-qm", "rules")
        base = self.git("rev-parse", "HEAD")
        (self.repo / "src/a.py").write_text("import acp.database.driver\n")
        self.git("add", "src/a.py"); self.git("commit", "-qm", "violating import")
        source = self.git("rev-parse", "HEAD")
        report = architecture_check(self.repo, base, source, base)
        self.assertFalse(report["passed"])
        self.assertEqual("API-DB", report["violations"][0]["rule_id"])
        (self.repo / "src/a.py").write_text("def broken(:\n")
        self.git("add", "src/a.py"); self.git("commit", "-qm", "invalid Python")
        self.assertEqual("UNVERIFIABLE", architecture_check(
            self.repo, base, self.git("rev-parse", "HEAD"), base)["result"])

    def test_architecture_rule_change_requires_approval(self):
        base = self.git("rev-parse", "HEAD")
        rules = self.repo / ".ai/architecture/rules.json"
        rules.parent.mkdir(parents=True)
        rules.write_text(json.dumps({"apiVersion": "acp.cirp/v1", "kind": "ArchitectureFitness",
                                     "rules": []}))
        self.git("add", ".ai/architecture/rules.json"); self.git("commit", "-qm", "rule change")
        report = architecture_check(self.repo, base, self.git("rev-parse", "HEAD"), base)
        self.assertFalse(report["passed"])
        self.assertEqual("REQUIRE_APPROVAL", report["result"])
