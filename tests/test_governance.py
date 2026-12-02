import concurrent.futures
from pathlib import Path
import tempfile
from datetime import datetime, timedelta, timezone
import unittest

from acp.core import Registry, Tasks, identity
from acp.decisions.manager import Decisions
from acp.governance.authority import resolve
from acp.governance.hierarchy import validate
from acp.storage import ACPError, Storage

class GovernanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Storage(Path(self.tmp.name) / "shared"); self.s.init()
        self.a = Registry(self.s).register(identity(), "CODEX")
        self.b = Registry(self.s).register(identity(), "CLAUDE")
        self.config = {"version": 1, "mode": "DOMAIN_BASED",
                       "users": {identity(): {"roles": ["TECHNICAL_LEAD"]}},
                       "authority_matrix": {"IMPLEMENTATION": [{"scope": "module:alpha", "roles": ["TECHNICAL_LEAD"],
                                                                     "max_risk": "LOW", "human_required": False}]},
                       "session_modes": {self.a["session_id"]: "DELEGATED", self.b["session_id"]: "ADVISORY"}}

    def tearDown(self): self.tmp.cleanup()

    def test_disabled_and_scope_deny(self):
        self.assertFalse(resolve({"mode": "DISABLED"}, "IMPLEMENTATION", "x", "LOW")["enabled"])
        with self.assertRaises(ACPError): resolve(self.config, "IMPLEMENTATION", "module:beta", "LOW")
        with self.assertRaises(ACPError): resolve(self.config, "IMPLEMENTATION", "module:alpha", "HIGH")
        with self.assertRaises(ACPError): validate({"a": "b", "b": "a"})

    def test_persistent_request_and_single_resolution(self):
        manager = Decisions(self.s, self.config)
        item = manager.request(self.b["session_id"], "IMPLEMENTATION", "module:alpha", "LOW", {"change": "x"})
        self.assertEqual(len(manager.inbox(identity())), 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda sid: _claim(manager, item["decision_id"], sid),
                                     [self.a["session_id"], self.b["session_id"]]))
        self.assertEqual(sum(outcomes), 1)
        winner = self.s.read(f"decisions/requests/{item['decision_id']}.json")["claimed_by"]
        if winner == self.b["session_id"]:
            with self.assertRaises(ACPError): manager.resolve(item["decision_id"], winner, "APPROVED", item["context_hash"], "ok")
        else:
            self.assertEqual(manager.resolve(item["decision_id"], winner, "APPROVED", item["context_hash"], "ok")["state"], "RESOLVED")
            with self.assertRaises(ACPError): manager.resolve(item["decision_id"], winner, "REJECTED", item["context_hash"], "no")

    def test_absent_user_inbox_persists(self):
        self.config["authority_matrix"]["IMPLEMENTATION"][0]["principals"] = ["uid:99999"]
        item = Decisions(self.s, self.config).request(self.a["session_id"], "IMPLEMENTATION", "module:alpha", "LOW", {"q": 1})
        self.assertEqual(self.s.list("decisions/requests")[0]["decision_id"], item["decision_id"])
        with self.assertRaises(ACPError): Decisions(self.s, self.config).inbox("uid:99999")

    def test_deadline_never_implies_approval(self):
        from acp.decisions.watcher import tick
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        item = Decisions(self.s, self.config).request(self.b["session_id"], "IMPLEMENTATION", "module:alpha",
                                                       "LOW", {"x": 1}, deadline=past,
                                                       absence_policy="DENY_ON_TIMEOUT")
        result = tick(self.s)
        self.assertEqual(result[0]["state"], "EXPIRED")
        self.assertIsNone(result[0]["resolution"])

    def test_policy_change_blocks_resolution(self):
        manager = Decisions(self.s, self.config)
        item = manager.request(self.b["session_id"], "IMPLEMENTATION", "module:alpha", "LOW", {"x": 1})
        manager.claim(item["decision_id"], self.a["session_id"])
        self.config["version"] = 2
        with self.assertRaises(ACPError): manager.resolve(item["decision_id"], self.a["session_id"],
                                                          "APPROVED", item["context_hash"], "old policy")

def _claim(manager, decision_id, session_id):
    try:
        manager.claim(decision_id, session_id)
        return True
    except ACPError: return False

if __name__ == "__main__": unittest.main()
