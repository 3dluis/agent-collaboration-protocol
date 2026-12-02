import json
import concurrent.futures
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from acp.ai.resources import AIResources
from acp.ai.pinning import ResourcePins
from acp.core import Registry, Tasks, identity
from acp.qa.defects import Defects
from acp.qa.tests import discover, run
from acp.qa.gates import check
from acp.qa.traceability import Traceability
from acp.qa.handoff import Handoffs
from acp.qa.integrity import compare as compare_test
from acp.qa.certification import Certifications
from acp.roles.access import authorize
from acp.storage import ACPError, Storage

class RolesAIQATests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"; self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.s = Storage(self.root / "shared"); self.s.init()
        self.policy = {"version": 1, "assignments": {identity(): ["QA_AUTOMATION_ENGINEER"]},
                       "protected": ["config/acp/**"],
                       "test_paths": ["tests/**", "**/tests/**"],
                       "role_permissions": {"QA_AUTOMATION_ENGINEER": ["READ", "WRITE_TEST", "EXECUTE_TEST"]}}
        self.patcher = patch("acp.roles.access.load_policy", return_value=self.policy)
        self.patcher.start()
        self.qa = Registry(self.s).register(identity(), "CODEX", role="QA_AUTOMATION_ENGINEER")
        self.dev = Registry(self.s).register(identity(), "CLAUDE", role="developer")

    def tearDown(self):
        self.patcher.stop(); self.tmp.cleanup()

    def test_qa_can_write_tests_but_not_source_or_symlink(self):
        (self.repo / "tests").mkdir()
        self.assertTrue(authorize(self.s, self.qa["session_id"], "WRITE", self.repo, "tests/test_feature.py")["allowed"])
        with self.assertRaises(ACPError): authorize(self.s, self.qa["session_id"], "WRITE", self.repo, "src/app.py")
        with self.assertRaises(ACPError): authorize(self.s, self.qa["session_id"], "WRITE", self.repo, "config/acp/roles.json")
        (self.repo / "tests" / "escape.py").symlink_to(self.root / "outside.py")
        with self.assertRaises(ACPError): authorize(self.s, self.qa["session_id"], "WRITE", self.repo, "tests/escape.py")
        with self.assertRaises(ACPError): authorize(self.s, self.qa["session_id"], "DEPLOY", self.repo)

    def test_defect_persists_and_invalid_transition_denied(self):
        defect = Defects(self.s).create(self.qa["agent_id"], "Incorrect result", "one", "two")
        self.assertEqual(self.s.read(f"defects/{defect['defect_id']}.json")["state"], "OPEN")
        with self.assertRaises(ACPError): Defects(self.s).transition(defect["defect_id"], self.qa["agent_id"], "CLOSED")

    def test_ai_resource_registry_duplicate_and_dependency(self):
        manager = AIResources(self.s, self.repo)
        def manifest(rid, name, deps=None):
            return {"apiVersion": "acp.ai/v1", "kind": "Skill",
                    "metadata": {"id": rid, "name": name, "version": "1.0.0"},
                    "spec": {"dependencies": deps or []}}
        with self.assertRaises(ACPError): manager.propose(self.qa["agent_id"], manifest("qa_denied", "QA denied"))
        first = manager.propose(self.dev["agent_id"], manifest("skill_one", "First"))
        self.assertEqual(manager.inspect("skill_one")["sha256"], first["sha256"])
        manager.propose(self.dev["agent_id"], manifest("skill_two", "Second", ["skill_one"]))
        self.assertEqual(manager.dependencies("skill_two")[0]["id"], "skill_one")
        with self.assertRaises(ACPError): manager.propose(self.dev["agent_id"], manifest("skill_three", "First"))
        with self.assertRaises(ACPError): manager.propose(self.dev["agent_id"], manifest("skill_one", "Other"))
        with self.assertRaises(ACPError): manager.publish("skill_one", self.dev["agent_id"], "missing")
        (self.repo / ".ai/resources/Skill/skill_one.json").write_text("tampered")
        with self.assertRaises(ACPError): manager.inspect("skill_one")

    def test_ai_pins_revalidate_transitive_revocation_and_session_scope(self):
        manager = AIResources(self.s, self.repo)
        def manifest(rid, deps=None):
            return {"apiVersion": "acp.ai/v1", "kind": "Skill",
                    "metadata": {"id": rid, "name": rid, "version": "1.0.0"},
                    "spec": {"dependencies": deps or []}}
        for rid, deps in (("shared_base", []), ("root_skill", ["shared_base"])):
            manager.propose(self.dev["agent_id"], manifest(rid, deps))
            # Publication authorization is outside this test; simulate a
            # published registry entry to exercise the runtime pin guard.
            self.s.mutate(f"ai/registry/{rid}.json", lambda x: {**x, "state": "PUBLISHED"})
        pins = ResourcePins(self.s, self.repo)
        pin = pins.pin(self.dev["session_id"], ["root_skill"])
        self.assertEqual(pin["sha256"], pins.pin(self.dev["session_id"], ["root_skill"])["sha256"])
        self.assertEqual(["root_skill", "shared_base"], sorted(pin["resources"]))
        self.assertTrue(pins.check_use(self.dev["session_id"], "root_skill", "READ")["allowed"])
        with self.assertRaises(ACPError): pins.check_use(self.qa["session_id"], "root_skill", "READ")
        with self.assertRaises(ACPError): pins.pin(self.dev["session_id"], ["shared_base"])
        with self.assertRaises(ACPError):
            manager.revoke("shared_base", self.dev["agent_id"], "missing", "security incident")
        with patch("acp.execution.gate.ExecutionGate.validate", return_value={"state": "ACTIVE"}):
            manager.revoke("shared_base", self.dev["agent_id"], "synthetic-token", "security incident")
        with self.assertRaises(ACPError): pins.validate(self.dev["session_id"])
        from acp.consistency.preflight import run as preflight
        report = preflight(self.s, self.dev["session_id"], "QG-CHANGE")
        self.assertIn("ai_resource_pins", [x["control"] for x in report["failed"]])

    def test_ai_pin_rejects_unpublished_and_tampered_declaration(self):
        manager = AIResources(self.s, self.repo)
        document = {"apiVersion": "acp.ai/v1", "kind": "Skill",
                    "metadata": {"id": "pending_skill", "name": "Pending", "version": "1.0.0"},
                    "spec": {"dependencies": []}}
        manager.propose(self.dev["agent_id"], document)
        pins = ResourcePins(self.s, self.repo)
        with self.assertRaises(ACPError): pins.pin(self.dev["session_id"], ["pending_skill"])
        self.s.mutate("ai/registry/pending_skill.json", lambda x: {**x, "state": "PUBLISHED"})
        pins.pin(self.dev["session_id"], ["pending_skill"])
        (self.repo / ".ai/resources/Skill/pending_skill.json").write_text("tampered")
        with self.assertRaises(ACPError): pins.validate(self.dev["session_id"])

    def test_framework_discovery_only_existing(self):
        self.assertEqual(discover(self.repo), [])
        (self.repo / "tests").mkdir(); (self.repo / "tests/test_one.py").write_text("pass")
        self.assertEqual(discover(self.repo), ["unittest"])

    def test_concurrent_ai_identifier_reservation(self):
        manager = AIResources(self.s, self.repo)
        declaration = {"apiVersion": "acp.ai/v1", "kind": "Skill",
                       "metadata": {"id": "shared_skill", "name": "Shared", "version": "1.0.0"},
                       "spec": {"dependencies": []}}
        def submit(_):
            try: return manager.propose(self.dev["agent_id"], declaration)["resource_id"]
            except ACPError: return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(submit, range(2)))
        self.assertEqual(outcomes.count("shared_skill"), 1)

    def test_qa_run_persists_result_without_stdout(self):
        (self.repo / "tests").mkdir()
        (self.repo / "tests/test_smoke.py").write_text(
            "import unittest\nclass Smoke(unittest.TestCase):\n def test_ok(self): self.assertTrue(True)\n")
        result = run(self.s, self.qa["agent_id"], self.repo, "unittest", timeout=10)
        self.assertEqual(result["outcome"], "PASSED")
        self.assertNotIn("output", result)
        self.assertEqual(self.s.read(f"qa/test-runs/{result['run_id']}.json")["run_id"], result["run_id"])

    def test_ready_and_done_gates_block_missing_quality_evidence(self):
        task = Tasks(self.s).create(self.qa["agent_id"], "Quality task")
        config = {"enabled": True, "ready": {"acceptance_required": True},
                  "done": {"passing_test_required": True, "open_defects_allowed": False,
                           "review_required": True}}
        with patch("acp.qa.gates.policy", return_value=config):
            self.assertIn("acceptance_missing", check(self.s, task, "ready")["failures"])
            with self.assertRaises(ACPError): Tasks(self.s).claim(task["task_id"], self.qa["agent_id"])
            task["acceptance"] = "Expected result"
            self.s.replace(f"tasks/{task['task_id']}.json", task)
            claimed = Tasks(self.s).claim(task["task_id"], self.qa["agent_id"])
            self.assertEqual(claimed["state"], "ASSIGNED")
            self.assertIn("passing_test_missing", check(self.s, claimed, "done")["failures"])

    def test_traceability_and_accepted_handoff(self):
        task = Tasks(self.s).create(self.qa["agent_id"], "Transferable", acceptance="done")
        Tasks(self.s).claim(task["task_id"], self.qa["agent_id"])
        other = Registry(self.s).register(identity(), "CLAUDE", role="QA_AUTOMATION_ENGINEER")
        trace = Traceability(self.s)
        link = trace.link(self.qa["agent_id"], "TASK", task["task_id"], "TEST_CASE", "case_1", "verified_by")
        self.assertEqual(trace.link(self.qa["agent_id"], "TASK", task["task_id"],
                                    "TEST_CASE", "case_1", "verified_by")["link_id"], link["link_id"])
        self.assertEqual(trace.gaps()["tasks_without_test_link"], [])
        checkpoint = {"checkpoint_id": "check_1", "session_id": self.qa["session_id"], "head": "abc"}
        checkpoint["sha256"] = hashlib.sha256(json.dumps(checkpoint, sort_keys=True).encode()).hexdigest()
        self.s.publish("checkpoints/check_1.json", checkpoint)
        offer = Handoffs(self.s).propose(task["task_id"], self.qa["agent_id"], other["agent_id"], "check_1")
        accepted = Handoffs(self.s).accept(offer["handoff_id"], other["agent_id"])
        self.assertEqual(accepted["state"], "ACCEPTED")
        self.assertEqual(self.s.read(f"tasks/{task['task_id']}.json")["owner"], other["agent_id"])
        with self.assertRaises(ACPError): Handoffs(self.s).accept(offer["handoff_id"], other["agent_id"])

    def test_test_integrity_flags_removed_assertion_and_skip(self):
        before = "def test_value():\n    assert 1 == 1\n"
        after = "import pytest\n@pytest.mark.skip\ndef test_value():\n    pass\n"
        report = compare_test("tests/test_value.py", before, after)
        self.assertEqual(report["status"], "REVIEW_REQUIRED")
        self.assertIn("fewer_assertions", report["reasons"])
        self.assertIn("new_skips", report["reasons"])

    def test_certification_requires_independent_os_principal(self):
        task = Tasks(self.s).create(self.qa["agent_id"], "Candidate")
        Tasks(self.s).claim(task["task_id"], self.qa["agent_id"])
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "Test"], check=True)
        (self.repo / "README").write_text("candidate")
        subprocess.run(["git", "-C", str(self.repo), "add", "README"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "candidate"], check=True)
        commit = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                                check=True, capture_output=True, text=True).stdout.strip()
        from acp.consistency.environment import capture as capture_environment
        environment = capture_environment(self.repo)
        self.s.publish("qa/test-runs/run_1.json", {"run_id": "run_1", "task_id": task["task_id"],
                                                  "commit": commit, "outcome": "PASSED",
                                                  "environment": environment,
                                                  "environment_after": {"matches": True}})
        request = Certifications(self.s).request(self.qa["agent_id"], task["task_id"], commit, ["run_1"])
        with self.assertRaises(ACPError):
            Certifications(self.s).certify(request["certification_id"], self.qa["agent_id"], self.repo)
        self.assertFalse(Certifications(self.s).validate(request["certification_id"], self.repo)["valid"])

    def test_certification_rejects_missing_or_drifted_environment(self):
        from acp.consistency.environment import capture as capture_environment
        task = Tasks(self.s).create(self.qa["agent_id"], "Environment candidate")
        Tasks(self.s).claim(task["task_id"], self.qa["agent_id"])
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "Test"], check=True)
        (self.repo / "README").write_text("candidate")
        subprocess.run(["git", "-C", str(self.repo), "add", "README"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "candidate"], check=True)
        commit = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                                check=True, capture_output=True, text=True).stdout.strip()
        run = {"run_id": "env-run", "task_id": task["task_id"], "commit": commit,
               "outcome": "PASSED"}
        self.s.publish("qa/test-runs/env-run.json", run)
        with self.assertRaises(ACPError):
            Certifications(self.s).request(self.qa["agent_id"], task["task_id"], commit, ["env-run"])
        environment = capture_environment(self.repo)
        self.s.replace("qa/test-runs/env-run.json", {**run, "environment": environment,
                       "environment_after": {"matches": True}})
        request = Certifications(self.s).request(self.qa["agent_id"], task["task_id"], commit, ["env-run"])
        self.s.mutate(f"qa/certifications/{request['certification_id']}.json",
                      lambda item: {**item, "state": "CERTIFIED"})
        self.assertTrue(Certifications(self.s).validate(request["certification_id"], self.repo)["valid"])
        (self.repo / "requirements.txt").write_text("example==1.0\n")
        self.assertFalse(Certifications(self.s).validate(request["certification_id"], self.repo)["valid"])

if __name__ == "__main__": unittest.main()
