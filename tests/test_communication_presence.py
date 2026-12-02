import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import sys

from acp.storage import ACPError, Storage
from acp.sessions.bootstrap import start, end
from acp.messaging.service import ReliableMessages
from acp.presence.service import Presence
from acp.core import identity, Tasks
from acp.events.replay import replay

class CommunicationPresenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"; self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.old = os.environ.get("ACP_HOME")
        os.environ["ACP_HOME"] = str(Path(self.tmp.name) / "state")
        self.s = Storage(); self.s.init()

    def tearDown(self):
        if self.old is None: os.environ.pop("ACP_HOME", None)
        else: os.environ["ACP_HOME"] = self.old
        self.tmp.cleanup()

    def test_offline_user_delivery_and_acks(self):
        sender = start(self.s, "CODEX")
        sid = sender["session_id"]
        aid = self.s.read(f"sessions/{sid}.json")["agent_id"]
        m = ReliableMessages(self.s)
        doc = m.send(aid, [{"type": "USER", "value": identity()}], "QUERY", {"text": "hello"},
                     idempotency_key="test-one")
        self.assertEqual(doc["message_id"], m.send(aid, [{"type": "USER", "value": identity()}],
                                               "QUERY", {"text": "hello"}, idempotency_key="test-one")["message_id"])
        end(self.s, sid)
        receiver = start(self.s, "CLAUDE")
        rid = self.s.read(f"sessions/{receiver['session_id']}.json")["agent_id"]
        self.assertEqual([doc["message_id"]], [x["message_id"] for x in m.inbox(rid)])
        m.claim(rid, doc["message_id"])
        m.acknowledge(rid, doc["message_id"], "ACK_COMPLETED")
        self.assertEqual([], m.inbox(rid))

    def test_runtime_fencing_and_failure_recovery(self):
        started = start(self.s, "CODEX")
        sid = started["session_id"]
        p = Presence(self.s)
        runtime = self.s.read(f"sessions/{sid}.json")["runtime"]["instance_id"]
        self.assertEqual("ONLINE", p.list()[0]["connection"])
        with self.assertRaises(ACPError): p.heartbeat(sid, "wrong-runtime")
        self.assertEqual(1, p.heartbeat(sid, runtime, progress=True)["sequence"])
        p.availability(sid, "BUSY", capacity=0)
        self.assertEqual("BUSY", p.list()[0]["availability"])
        self.assertEqual("UNKNOWN", p.user_availability()["availability"])
        p.user_availability("AWAY")
        self.assertEqual("AWAY", p.user_availability()["availability"])
        aid = self.s.read(f"sessions/{sid}.json")["agent_id"]
        task = Tasks(self.s).create(aid, "unfinished")
        Tasks(self.s).claim(task["task_id"], aid)
        self.s.mutate(f"presence/sessions/{sid}.json",
                      lambda x: {**x, "heartbeat_epoch": 1})
        self.assertEqual([sid], p.reconcile(suspected=1, unreachable=2, lost=3)["changed_sessions"])
        self.assertEqual("LOST", p.list()[0]["health"])
        self.assertTrue(self.s.list("incidents/session-failures"))
        self.assertEqual("RECOVERY_REQUIRED", self.s.read(f"tasks/{task['task_id']}.json")["recovery_state"])
        self.assertEqual("SESSION_LOST", p.notifications()[0]["type"])
        p.reconcile(suspected=1, unreachable=2, lost=3)
        self.assertEqual(1, len(p.notifications()))

    def test_one_consumer_claim_is_exclusive_across_processes(self):
        first = start(self.s, "CODEX")
        second = start(self.s, "CLAUDE")
        aid1 = self.s.read(f"sessions/{first['session_id']}.json")["agent_id"]
        aid2 = self.s.read(f"sessions/{second['session_id']}.json")["agent_id"]
        msg = ReliableMessages(self.s).send(aid1, [{"type": "USER", "value": identity()}],
                                           "QUERY", {"question": "race"}, delivery="ONE")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        procs = [subprocess.Popen([sys.executable, "-m", "acp", "communication", "claim", aid,
                                   msg["message_id"]], cwd=self.repo, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for aid in (aid1, aid2)]
        results = [p.communicate(timeout=10) or p.returncode for p in procs]
        self.assertEqual(1, sum(p.returncode == 0 for p in procs), results)

    def test_tampered_message_rejected(self):
        first = start(self.s, "CODEX")
        aid = self.s.read(f"sessions/{first['session_id']}.json")["agent_id"]
        m = ReliableMessages(self.s)
        doc = m.send(aid, [{"type": "USER", "value": identity()}], "QUERY", {"text": "original"})
        self.s.mutate(f"messages/records/{doc['message_id']}.json",
                      lambda x: {**x, "payload": {"text": "altered"}})
        with self.assertRaises(ACPError): m.inbox(aid)

    def test_processing_retries_end_in_dead_letter(self):
        first = start(self.s, "CODEX")
        aid = self.s.read(f"sessions/{first['session_id']}.json")["agent_id"]
        m = ReliableMessages(self.s)
        doc = m.send(aid, [{"type": "USER", "value": identity()}], "QUERY", {"text": "retry"},
                     delivery="ONE")
        for attempt in range(5):
            state = m.claim(aid, doc["message_id"])
            self.assertEqual(attempt + 1, state["attempts"])
            self.s.mutate(f"messages/states/{doc['message_id']}-one.json",
                          lambda x: {**x, "lease_expires": 0})
        with self.assertRaises(ACPError): m.claim(aid, doc["message_id"])
        self.assertEqual([], m.inbox(aid))
        self.assertEqual(doc["message_id"], self.s.list("messages/dead-letter")[0]["message_id"])

    def test_event_replay_cursor(self):
        first = start(self.s, "CODEX")
        sid = first["session_id"]
        initial = replay(self.s, sid, advance=True)
        self.assertTrue(initial["events"])
        self.assertFalse(replay(self.s, sid)["events"])
        Presence(self.s).availability(sid, "BUSY")
        new = replay(self.s, sid, advance=True)
        self.assertEqual("SESSION_AVAILABILITY_CHANGED", new["events"][-1]["type"])
        self.assertFalse(replay(self.s, sid)["events"])

if __name__ == "__main__": unittest.main()
