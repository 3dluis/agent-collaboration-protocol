import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from acp.storage import ACPError, Storage
from acp.sessions.bootstrap import start, end
from acp.core import identity
from acp.messaging.service import ReliableMessages
from acp.presence.service import Presence
from acp.watcher.service import Supervisor

class WatcherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"; self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.previous = os.environ.get("ACP_HOME")
        os.environ["ACP_HOME"] = str(Path(self.tmp.name) / "state")
        self.s = Storage(); self.s.init()

    def tearDown(self):
        if self.previous is None: os.environ.pop("ACP_HOME", None)
        else: os.environ["ACP_HOME"] = self.previous
        self.tmp.cleanup()

    def test_project_watcher_operates_after_all_sessions_end(self):
        session = start(self.s, "CODEX")
        sid = session["session_id"]
        aid = self.s.read(f"sessions/{sid}.json")["agent_id"]
        ReliableMessages(self.s).send(aid, [{"type": "USER", "value": identity()}],
                                      "QUERY", {"question": "offline"})
        end(self.s, sid)
        result = Supervisor(self.s, scope="project").run(once=True)
        self.assertEqual("project", result["scope"])
        self.assertEqual(1, result["summary"]["canonical_messages"])
        self.assertEqual("STOPPED", self.s.read("watchers/project.json")["state"])
        self.assertEqual("OFFLINE", Presence(self.s).list()[0]["connection"])

    def test_bash_project_launcher_runs_without_agent(self):
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        launcher = Path(__file__).resolve().parents[1] / "bin/acp-project-watch"
        result = subprocess.run([str(launcher), "--once"], cwd=self.repo, env=env,
                                capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn('"scope": "project"', result.stdout)

    def test_session_watcher_does_not_heartbeat_agent(self):
        session = start(self.s, "CODEX")
        sid = session["session_id"]
        runtime = self.s.read(f"sessions/{sid}.json")["runtime"]["instance_id"]
        self.s.mutate(f"presence/sessions/{sid}.json", lambda x: {**x, "heartbeat_epoch": 1})
        before = self.s.read(f"presence/sessions/{sid}.json")["sequence"]
        result = Supervisor(self.s, scope="session", session_id=sid, runtime_id=runtime).run(once=True)
        self.assertIn(sid, result["summary"]["presence_changes"])
        self.assertEqual(before, self.s.read(f"presence/sessions/{sid}.json")["sequence"])
        with self.assertRaises(ACPError):
            Supervisor(self.s, scope="session", session_id=sid, runtime_id="stale").run(once=True)

    def test_project_watcher_reconciles_expired_processing(self):
        session = start(self.s, "CODEX")
        sid = session["session_id"]
        aid = self.s.read(f"sessions/{sid}.json")["agent_id"]
        m = ReliableMessages(self.s)
        doc = m.send(aid, [{"type": "USER", "value": identity()}], "QUERY", {"text": "pending"},
                     delivery="ONE")
        m.claim(aid, doc["message_id"])
        self.s.mutate(f"messages/states/{doc['message_id']}-one.json",
                      lambda x: {**x, "lease_expires": 0})
        summary = Supervisor(self.s, scope="project").run(once=True)["summary"]
        self.assertEqual(1, summary["processing"]["retry"])
        with self.assertRaises(ACPError): m.claim(aid, doc["message_id"])

    def test_project_watcher_marks_session_watcher_unreachable(self):
        session = start(self.s, "CODEX")
        sid = session["session_id"]
        runtime = self.s.read(f"sessions/{sid}.json")["runtime"]["instance_id"]
        Supervisor(self.s, scope="session", session_id=sid, runtime_id=runtime).run(once=True)
        self.s.mutate(f"watchers/sessions/{sid}.json",
                      lambda x: {**x, "state": "RUNNING", "heartbeat_epoch": 1})
        summary = Supervisor(self.s, scope="project").run(once=True)["summary"]
        self.assertEqual([sid], summary["session_watchers_unreachable"])
        self.assertEqual("UNREACHABLE", self.s.read(f"watchers/sessions/{sid}.json")["state"])
        self.assertEqual("HEALTHY", Presence(self.s).list()[0]["health"])

    def test_project_watcher_records_recovery_after_unclean_stop(self):
        self.s.publish("watchers/project.json", {"state": "RUNNING", "watcher_id": "previous",
                                                  "heartbeat_epoch": 1})
        Supervisor(self.s, scope="project").run(once=True)
        self.assertTrue(any(e.get("type") == "WATCHER_RECOVERED" for e in self.s.list("events")))

    def test_second_project_watcher_is_rejected(self):
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        first = subprocess.Popen([sys.executable, "-m", "acp", "watch", "--scope", "project",
                                  "--interval", ".2", "--duration", "2"], cwd=self.repo, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(50):
                try:
                    if self.s.read("watchers/project.json")["state"] == "RUNNING": break
                except ACPError: pass
                time.sleep(.02)
            else: self.fail("project watcher did not start")
            second = subprocess.run([sys.executable, "-m", "acp", "watch", "--scope", "project",
                                     "--once"], cwd=self.repo, env=env, capture_output=True, text=True)
            self.assertEqual(3, second.returncode, second.stderr)
            first.communicate(timeout=5)
            self.assertEqual(0, first.returncode)
        finally:
            if first.poll() is None:
                first.terminate(); first.communicate(timeout=5)

if __name__ == "__main__": unittest.main()
