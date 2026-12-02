import concurrent.futures
import json
import os
from pathlib import Path
import tempfile
import unittest

from acp.core import Context, Locks, Messenger, Registry, Reviews, Tasks, identity
from acp.identity.session_identity import generate, short
from acp.sessions.lifecycle import create
from acp.sessions.recovery import resume
from acp.storage import ACPError, Storage

class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Storage(Path(self.tmp.name) / "shared")
        self.s.init()
        self.a = Registry(self.s).register(identity(), "CODEX")
        self.b = Registry(self.s).register(identity(), "CLAUDE")

    def tearDown(self): self.tmp.cleanup()

    def test_identity_and_sessions(self):
        self.assertNotEqual(self.a["session_id"], self.b["session_id"])
        self.assertIn("-CODEX-", self.a["session_id"])
        self.assertEqual(len(self.a["session_id"].rsplit("-", 1)[-1]), 32)
        with self.assertRaises(ACPError): Registry(self.s).register("another_person", "CODEX")
        self.assertNotEqual(generate("same", "CODEX"), generate("same", "CODEX"))
        child = create(self.s, "CUSTOM", parent_id=self.a["session_id"])
        registered = Registry(self.s).register(identity(), "CUSTOM", agent_id=child["agent_id"],
                                               session_id=child["session_id"], parent_id=self.a["agent_id"])
        self.assertEqual(registered["parent_id"], self.a["agent_id"])

    def test_message_idempotency_and_ack(self):
        m = Messenger(self.s)
        one = m.send(self.a["agent_id"], [self.b["agent_id"]], "QUERY", {"text": "hello"}, idempotency_key="same")
        two = m.send(self.a["agent_id"], [self.b["agent_id"]], "QUERY", {"text": "hello"}, idempotency_key="same")
        self.assertEqual(one["message_id"], two["message_id"])
        self.assertEqual(len(m.inbox(self.b["agent_id"])), 1)
        m.ack(self.b["agent_id"], one["message_id"], processed=True)
        self.assertEqual(m.inbox(self.b["agent_id"]), [])
        self.assertIsNotNone(m.ack(self.b["agent_id"], one["message_id"])["processed_at"])

    def test_concurrent_task_claim(self):
        task = Tasks(self.s).create(self.a["agent_id"], "work")
        def claim(agent):
            try: return Tasks(self.s).claim(task["task_id"], agent)["owner"]
            except ACPError: return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, [self.a["agent_id"], self.b["agent_id"]]))
        self.assertEqual(sum(x is not None for x in results), 1)

    def test_concurrent_exclusive_lock_and_fence(self):
        def take(agent):
            try: return Locks(self.s).acquire("file:src/a.py", agent)
            except ACPError: return None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(take, [self.a["agent_id"], self.b["agent_id"]]))
        self.assertEqual(sum(x is not None for x in results), 1)
        winner = next(x for x in results if x)
        _, hold = next(iter(winner["holders"].items()))
        owner = hold["agent_id"]
        Locks(self.s).release("file:src/a.py", owner, hold["fence"])
        with self.assertRaises(ACPError): Locks(self.s).renew("file:src/a.py", owner, hold["fence"])

    def test_review_hash_and_recovery(self):
        review = Reviews(self.s).request(self.a["agent_id"], "change", "abc", self.b["agent_id"])
        with self.assertRaises(ACPError): Reviews(self.s).submit(review["review_id"], self.b["agent_id"], "APPROVED", "def")
        self.assertEqual(Reviews(self.s).submit(review["review_id"], self.b["agent_id"], "APPROVED", "abc")["status"], "APPROVED")
        self.assertFalse(Reviews(self.s).verify(review["review_id"], "def")["valid"])
        from acp.sessions.lifecycle import status
        status(self.s, self.a["session_id"], "SUSPENDED")
        recovered = resume(self.s, self.a["session_id"])
        self.assertEqual(recovered["session_id"], self.a["session_id"])
        self.assertEqual(recovered["status"], "RECOVERING")

    def test_storage_security_and_context(self):
        with self.assertRaises(ACPError): self.s.path("../escape")
        with self.assertRaises(ACPError): self.s.publish("context/bad.json", {"blob": "x" * 2_000_000})
        c = Context(self.s).publish(self.a["agent_id"], "contract", "API", "v1")
        self.assertEqual(Context(self.s).search("API")[0]["hash"], c["hash"])

    def test_audit_detects_tampering(self):
        from acp.cli import execute, parser
        self.assertTrue(execute(parser().parse_args(["audit", "verify"]), self.s)["valid"])
        event = self.s.list("audit")[0]
        event["result"] = "forged"
        self.s.replace(f"audit/{event['event_id']}.json", event)
        self.assertFalse(execute(parser().parse_args(["audit", "verify"]), self.s)["valid"])

if __name__ == "__main__": unittest.main()
