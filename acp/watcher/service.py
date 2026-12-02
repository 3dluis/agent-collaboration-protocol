"""Independent project and session supervision over ACP_HOME."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import time
import uuid
from pathlib import Path

from acp.core import Messenger, audit, event, identity
from acp.messaging.service import ReliableMessages
from acp.presence.service import Presence
from acp.storage import ACPError, Storage, safe_id, utc

@contextlib.contextmanager
def _leader(s: Storage, key: str):
    """Nonblocking OS lock; file existence is never treated as ownership."""
    name = hashlib.sha256(key.encode()).hexdigest()
    folder = s.path("tmp/guards")
    folder.mkdir(parents=True, exist_ok=True)
    if os.getenv("ACP_SHARED_GID") is not None: os.chmod(folder, 0o2770)
    path = folder / ("watcher-" + name + ".lock")
    with open(path, "a+b") as handle:
        if os.getenv("ACP_SHARED_GID") is not None: os.chmod(path, 0o660)
        if os.name == "nt":
            import msvcrt
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0: handle.write(b"0"); handle.flush()
            handle.seek(0)
            try: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc: raise ACPError("watcher already running", 3) from exc
        else:
            import fcntl
            try: fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc: raise ACPError("watcher already running", 3) from exc
        try: yield
        finally:
            if os.name == "nt":
                handle.seek(0); msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

class Supervisor:
    def __init__(self, s: Storage, *, scope: str, session_id: str | None = None,
                 runtime_id: str | None = None):
        if scope not in ("project", "session"): raise ACPError("invalid watcher scope")
        if scope == "session" and (not session_id or not runtime_id):
            raise ACPError("session watcher requires session and runtime")
        self.s, self.scope = s, scope
        self.session_id = safe_id(session_id) if session_id else None
        self.runtime_id = runtime_id
        self.watcher_id = str(uuid.uuid4())
        self.path = (f"watchers/sessions/{self.session_id}.json" if scope == "session"
                     else "watchers/project.json")

    def _validate(self):
        if not self.s.doctor()["safe_writes"]: raise ACPError("watcher storage unavailable", 4)
        if self.scope == "session":
            session = self.s.read(f"sessions/{self.session_id}.json")
            if session["principal"] != identity() or session["runtime"]["instance_id"] != self.runtime_id:
                raise ACPError("session watcher runtime mismatch", 5)
            if session["status"] == "TERMINATED": raise ACPError("session terminated", 5)

    def _state(self, state: str, *, summary: dict | None = None):
        def change(x):
            x.update({"scope": self.scope, "session_id": self.session_id,
                      "watcher_id": self.watcher_id, "runtime_id": self.runtime_id,
                      "principal": identity(), "host": socket.gethostname(), "pid": os.getpid(),
                      "state": state, "heartbeat_at": utc(), "heartbeat_epoch": time.time(),
                      "sequence": x.get("sequence", 0) + 1})
            if summary is not None: x["last_summary"] = summary
            return x
        return self.s.mutate(self.path, change, create={})

    def tick(self) -> dict:
        self._validate()
        presence = Presence(self.s).reconcile(session_id=self.session_id)
        if self.scope == "project":
            config_path = Path.cwd() / "config/acp/presence.json"
            policy = json.loads(config_path.read_text()) if config_path.is_file() else {}
            stale_after = policy.get("session_watcher_stale_after_seconds", 90)
            if (not isinstance(stale_after, (int, float)) or isinstance(stale_after, bool)
                    or stale_after <= 0): raise ACPError("invalid session watcher timeout")
            stale_watchers = []
            for item in self.s.list("watchers/sessions"):
                if item.get("state") != "RUNNING" or time.time() - item.get("heartbeat_epoch", 0) <= stale_after:
                    continue
                path = f"watchers/sessions/{safe_id(item['session_id'])}.json"
                def mark(x):
                    if (x.get("watcher_id") == item["watcher_id"] and x.get("state") == "RUNNING"
                            and time.time() - x.get("heartbeat_epoch", 0) > stale_after):
                        x["state"] = "UNREACHABLE"
                    return x
                updated = self.s.mutate(path, mark)
                if updated["state"] == "UNREACHABLE":
                    stale_watchers.append(item["session_id"])
                    event(self.s, "SESSION_WATCHER_UNREACHABLE", session_id=item["session_id"],
                          watcher_id=item["watcher_id"])
            repaired = ReliableMessages(self.s).reconcile()["repaired_routes"]
            from acp.tasks.assignment import TaskAssignments
            repaired_tasks = TaskAssignments(self.s).reconcile_routes()["repaired_task_routes"]
            from acp.instructions.manager import Instructions
            instructions = Instructions(self.s).reconcile()
            from acp.development_cases.manager import Cases
            case_conflicts = Cases(self.s).reconcile_conflicts()
            from acp.consistency.reconciliation import reconcile as reconcile_context
            context_incidents = reconcile_context(self.s)
            guardrail_drift = 0
            directory = Path.cwd() / ".ai/guardrails"
            if (directory / "catalog.json").is_file():
                from acp.guardrail_registry import drift
                from acp.storage import digest
                report = drift(directory)
                guardrail_drift = report["count"]
                if guardrail_drift:
                    key = digest(report["drift"])
                    try:
                        self.s.publish(f"guardrails/drift/{key}.json",
                                       {"detected_at": utc(), "changes": report["drift"]})
                    except ACPError as exc:
                        if exc.code != 3: raise
                    else: event(self.s, "GUARDRAIL_DRIFT_DETECTED", count=guardrail_drift)
            processing = ReliableMessages(self.s).reconcile_processing()
            expired_legacy = Messenger(self.s).sweep_expired()
            pending = len(self.s.list("messages/records"))
            recovery = len([t for t in self.s.list("tasks")
                            if t.get("recovery_state") == "RECOVERY_REQUIRED"])
            decisions = len([d for d in self.s.list("decisions/requests")
                             if d.get("state") == "PENDING"])
            summary = {"presence_changes": presence["changed_sessions"],
                       "session_watchers_unreachable": stale_watchers,
                       "repaired_routes": repaired, "processing": processing,
                       "repaired_task_routes": repaired_tasks,
                       "instructions": instructions,
                       "case_conflicts": case_conflicts,
                       "context_incidents": context_incidents,
                       "guardrail_drift": guardrail_drift,
                       "expired_legacy_messages": expired_legacy,
                       "canonical_messages": pending, "tasks_recovery_required": recovery,
                       "decisions_pending": decisions}
        else:
            summary = {"presence_changes": presence["changed_sessions"]}
        self._state("RUNNING", summary=summary)
        return summary

    def run(self, *, interval: float = 5.0, duration: float | None = None,
            once: bool = False) -> dict:
        if interval < .2 or (duration is not None and duration <= 0):
            raise ACPError("invalid watcher interval or duration")
        self._validate()
        key = "project" if self.scope == "project" else f"session:{self.session_id}"
        started = time.monotonic()
        with _leader(self.s, key):
            prior = None
            try: prior = self.s.read(self.path)
            except ACPError as exc:
                if exc.code != 3: raise
            if prior and prior.get("state") == "RUNNING" and prior.get("watcher_id") != self.watcher_id:
                event(self.s, "WATCHER_RECOVERED", scope=self.scope, session_id=self.session_id,
                      previous_watcher_id=prior["watcher_id"])
            self._state("RUNNING")
            event(self.s, "WATCHER_STARTED", scope=self.scope, session_id=self.session_id,
                  watcher_id=self.watcher_id)
            audit(self.s, self.watcher_id, "watcher.start", "ok", scope=self.scope,
                  session_id=self.session_id)
            failed = False
            try:
                summary = {}
                while True:
                    summary = self.tick()
                    if once or (duration is not None and time.monotonic() - started >= duration): break
                    time.sleep(interval if duration is None else min(interval, max(0, duration - (time.monotonic() - started))))
                return {"watcher_id": self.watcher_id, "scope": self.scope, "summary": summary}
            except BaseException:
                failed = True
                raise
            finally:
                try:
                    self._state("FAILED" if failed else "STOPPED")
                    audit(self.s, self.watcher_id, "watcher.stop", "error" if failed else "ok", scope=self.scope,
                          session_id=self.session_id)
                except (ACPError, OSError): pass
