import tempfile
from pathlib import Path
import unittest

from acp.approvals.quorum import evaluate
from acp.approvals.manager import Approvals
from acp.artifacts.registry import Artifacts
from acp.core import Registry, identity
from acp.execution.gate import ExecutionGate
from acp.storage import ACPError, Storage

class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.s = Storage(self.root / "shared"); self.s.init()
        self.a = Registry(self.s).register(identity(), "CODEX")
        self.b = Registry(self.s).register(identity(), "CLAUDE")
        (self.root / "plan.md").write_text("plan v1")

    def tearDown(self): self.tmp.cleanup()

    def test_risk_floor_and_same_user_sessions(self):
        artifact = Artifacts(self.s).register(self.a["agent_id"], "SECURITY_POLICY", self.root,
                                              ["plan.md"], proposed_risk="LOW")
        self.assertEqual(artifact["risk"]["level"], "CRITICAL")
        with self.assertRaises(ACPError):
            Approvals(self.s).request(artifact["artifact_id"], self.a["agent_id"],
                                      {"kind": "TWO_EYES", "human_required": 0}, operation="implement", scope="plan")
        request = Approvals(self.s).request(artifact["artifact_id"], self.a["agent_id"],
                                            {"kind": "EIGHT_EYES", "human_required": 2}, operation="implement", scope="plan")
        with self.assertRaises(ACPError): Approvals(self.s).vote(request["request_id"], self.b["agent_id"], "APPROVED")
        with self.assertRaises(ACPError): ExecutionGate(self.s).authorize(request["request_id"], self.a["agent_id"], "implement", "plan")

    def test_quorum_counts_distinct_principals(self):
        votes = [{"principal": "uid:2", "verdict": "APPROVED", "human_verified": False},
                 {"principal": "uid:2", "verdict": "APPROVED", "human_verified": False},
                 {"principal": "uid:3", "verdict": "APPROVED", "human_verified": False}]
        self.assertTrue(evaluate({"kind": "FOUR_EYES", "human_required": 0}, votes, "uid:1")["satisfied"])
        self.assertFalse(evaluate({"kind": "SIX_EYES", "human_required": 0}, votes, "uid:1")["satisfied"])
        self.assertFalse(evaluate({"kind": "FOUR_EYES", "human_required": 1}, votes, "uid:1")["satisfied"])

    def test_artifact_change_invalidates_authorization(self):
        from acp.artifacts.integrity import verify
        artifact = Artifacts(self.s).register(self.a["agent_id"], "IMPLEMENTATION_PLAN", self.root, ["plan.md"])
        self.assertTrue(verify(self.root, artifact["manifest"]))
        request = Approvals(self.s).request(artifact["artifact_id"], self.a["agent_id"],
                                            {"kind": "TWO_EYES", "human_required": 0}, operation="implement", scope="plan")
        (self.root / "plan.md").write_text("plan v2")
        self.assertFalse(verify(self.root, artifact["manifest"]))
        updated = Artifacts(self.s).update(artifact["artifact_id"], self.a["agent_id"], ["plan.md"])
        self.assertEqual(updated["version"], 2)
        self.assertEqual(self.s.read(f"approvals/requests/{request['request_id']}.json")["state"], "INVALIDATED")

    def test_request_binds_operation_scope_and_current_content(self):
        artifact = Artifacts(self.s).register(self.a["agent_id"], "IMPLEMENTATION_PLAN", self.root, ["plan.md"])
        policy = {"kind": "TWO_EYES", "human_required": 0}
        request = Approvals(self.s).request(artifact["artifact_id"], self.a["agent_id"], policy,
                                            operation="implement", scope="module-a")
        self.assertEqual(request["operation"], "implement")
        self.assertEqual(request["scope"], "module-a")
        with self.assertRaises(ACPError):
            ExecutionGate(self.s).authorize(request["request_id"], self.a["agent_id"], "deploy", "module-a")
        (self.root / "plan.md").write_text("changed")
        with self.assertRaises(ACPError):
            Approvals(self.s).request(artifact["artifact_id"], self.a["agent_id"], policy,
                                      operation="implement", scope="module-a")

if __name__ == "__main__": unittest.main()
