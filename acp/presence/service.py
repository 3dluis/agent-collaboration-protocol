"""Deterministic, multidimensional presence with conservative failure detection."""
from __future__ import annotations

import time
import json
import hashlib
from pathlib import Path
from acp.core import audit, event, identity
from acp.storage import ACPError, Storage, safe_id, utc

AVAILABILITY = {"AVAILABLE", "BUSY", "LIMITED", "DO_NOT_DISTURB", "UNAVAILABLE", "OFFLINE"}
ACTIVITY = {"IDLE", "WORKING", "WAITING", "REVIEWING", "TESTING", "SUSPENDED"}
HUMAN_AVAILABILITY = {"AVAILABLE", "BUSY", "AWAY", "OUT_OF_OFFICE", "OFFLINE", "UNKNOWN"}

class Presence:
    def __init__(self, s: Storage): self.s = s

    def _session(self, sid: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(sid)}.json")
        if session["principal"] != identity(): raise ACPError("session belongs to another principal", 5)
        return session

    def online(self, sid: str) -> dict:
        session = self._session(sid)
        runtime = session["runtime"]
        path = f"presence/sessions/{sid}.json"
        def change(p):
            if p.get("runtime_id") == runtime["instance_id"] and p.get("connection") == "ONLINE":
                return p
            p.update({"session_id": sid, "agent_id": session["agent_id"],
                      "principal": session["principal"], "runtime_id": runtime["instance_id"],
                      "host": runtime["host"], "pid": runtime["pid"],
                      "connection": "ONLINE", "lifecycle": session["status"],
                      "activity": "IDLE", "availability": "AVAILABLE", "health": "HEALTHY",
                      "capacity": {"remaining": 1}, "sequence": 0, "heartbeat_epoch": time.time(),
                      "heartbeat_at": utc(), "last_progress_at": utc(), "updated_at": utc()})
            return p
        record = self.s.mutate(path, change, create={})
        event(self.s, "SESSION_ONLINE", session_id=sid, runtime_id=runtime["instance_id"])
        audit(self.s, session["agent_id"], "presence.online", "ok", session_id=sid)
        return record

    def heartbeat(self, sid: str, runtime_id: str, *, activity: str | None = None,
                  progress: bool = False) -> dict:
        session = self._session(sid)
        if session["status"] == "TERMINATED": raise ACPError("terminated session", 5)
        if runtime_id != session["runtime"]["instance_id"]: raise ACPError("stale runtime", 5)
        if activity is not None and activity not in ACTIVITY: raise ACPError("invalid activity")
        path = f"presence/sessions/{sid}.json"
        def change(p):
            if p.get("runtime_id") != runtime_id: raise ACPError("presence runtime mismatch", 5)
            if p["connection"] in ("OFFLINE", "QUARANTINED"):
                raise ACPError("session requires recovery", 5)
            p["sequence"] += 1
            p["heartbeat_epoch"] = time.time(); p["heartbeat_at"] = utc()
            p["health"] = "HEALTHY"; p["connection"] = "ONLINE"
            p["lifecycle"] = session["status"]
            if activity is not None: p["activity"] = activity
            if progress: p["last_progress_at"] = utc()
            p["updated_at"] = utc()
            return p
        record = self.s.mutate(path, change)
        audit(self.s, session["agent_id"], "presence.heartbeat", "ok", session_id=sid,
              runtime_id=runtime_id, sequence=record["sequence"])
        return record

    def availability(self, sid: str, value: str, *, capacity: int | None = None) -> dict:
        session = self._session(sid)
        if value not in AVAILABILITY: raise ACPError("invalid availability")
        if capacity is not None and not 0 <= capacity <= 100: raise ACPError("invalid capacity")
        if session["status"] == "TERMINATED": raise ACPError("terminated session", 5)
        runtime_id = session["runtime"]["instance_id"]
        def change(p):
            if p.get("runtime_id") != runtime_id or p["connection"] != "ONLINE":
                raise ACPError("inactive runtime", 5)
            old = p["availability"]
            p["availability"] = value
            if capacity is not None: p["capacity"] = {"remaining": capacity}
            p["updated_at"] = utc()
            p["previous_availability"] = old
            return p
        record = self.s.mutate(f"presence/sessions/{sid}.json", change)
        event(self.s, "SESSION_AVAILABILITY_CHANGED", session_id=sid, availability=value)
        audit(self.s, session["agent_id"], "presence.availability", "ok", value=value)
        return record

    def offline(self, sid: str) -> dict:
        session = self._session(sid)
        def change(p):
            p["connection"] = "OFFLINE"; p["availability"] = "OFFLINE"
            p["lifecycle"] = session["status"]; p["updated_at"] = utc()
            return p
        return self.s.mutate(f"presence/sessions/{sid}.json", change)

    def list(self, **filters) -> list[dict]:
        sessions = {x["session_id"]: x for x in self.s.list("sessions")}
        result = []
        for p in self.s.list("presence/sessions"):
            session = sessions.get(p["session_id"], {})
            public = {k: p.get(k) for k in ("session_id", "agent_id", "connection", "lifecycle",
                      "activity", "availability", "health", "capacity", "heartbeat_at", "last_progress_at")}
            public.update({k: session.get(k) for k in ("agent_type", "project", "team", "role", "principal")})
            if all(public.get(k) == v for k, v in filters.items() if v): result.append(public)
        return result

    def reconcile(self, *, suspected: int | None = None, unreachable: int | None = None,
                  lost: int | None = None, session_id: str | None = None) -> dict:
        config_path = Path.cwd() / "config/acp/presence.json"
        config = json.loads(config_path.read_text()) if config_path.is_file() else {}
        suspected = config.get("suspected_after_seconds", 60) if suspected is None else suspected
        unreachable = config.get("unreachable_after_seconds", 120) if unreachable is None else unreachable
        lost = config.get("lost_after_seconds", 300) if lost is None else lost
        if (not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                    for x in (suspected, unreachable, lost))
                or not 0 < suspected < unreachable < lost):
            raise ACPError("invalid presence thresholds")
        changed = []
        for prior in self.s.list("presence/sessions"):
            if session_id and prior["session_id"] != safe_id(session_id): continue
            if prior["connection"] in ("OFFLINE", "QUARANTINED"): continue
            try: session = self.s.read(f"sessions/{safe_id(prior['session_id'])}.json")
            except ACPError: continue
            if session["status"] == "TERMINATED": continue
            age = time.time() - prior.get("heartbeat_epoch", 0)
            if age < suspected: continue
            health = "SUSPECTED" if age < unreachable else "UNREACHABLE" if age < lost else "LOST"
            # A missing local PID is useful only when the PID belongs to a long running
            # agent process; CLI runtimes are short lived and provide no such evidence.
            def change(p):
                if p.get("runtime_id") != prior["runtime_id"] or p["heartbeat_epoch"] != prior["heartbeat_epoch"]:
                    return p
                if p["health"] == health: return p
                p["health"] = health; p["connection"] = "SUSPECTED" if health == "SUSPECTED" else "UNREACHABLE"
                p["availability"] = "UNAVAILABLE"; p["updated_at"] = utc()
                return p
            updated = self.s.mutate(f"presence/sessions/{safe_id(prior['session_id'])}.json", change)
            if updated["health"] != prior["health"]:
                changed.append(updated["session_id"])
                event(self.s, "SESSION_" + health, session_id=updated["session_id"])
            if updated["health"] == "LOST": self._orphan(updated)
        return {"changed_sessions": changed}

    def _orphan(self, p: dict) -> None:
        sid = p["session_id"]
        tasks = [t for t in self.s.list("tasks") if t.get("owner") == p["agent_id"]
                 and t.get("state") not in ("COMPLETED", "CANCELLED")]
        distributed = [t for t in self.s.list("tasks/registry") if t.get("owner_session") == sid
                       and t.get("state") in ("ACCEPTED", "READY", "WAITING_DEPENDENCY", "IN_PROGRESS",
                                              "BLOCKED", "PAUSED", "UNDER_REVIEW", "RECOVERY_REQUIRED")]
        incident = {"session_id": sid, "runtime_id": p["runtime_id"], "health": "LOST",
                    "detected_at": utc(), "tasks": [t["task_id"] for t in tasks + distributed],
                    "workspaces_preserved": True}
        path = f"incidents/session-failures/{safe_id(sid)}-{safe_id(p['runtime_id'])}.json"
        try: self.s.publish(path, incident)
        except ACPError as exc:
            if exc.code != 3: raise
            incident = self.s.read(path)
        for task in tasks:
            if task.get("recovery_state") == "RECOVERY_REQUIRED": continue
            def mark(x):
                if x.get("owner") == p["agent_id"] and x.get("state") not in ("COMPLETED", "CANCELLED"):
                    x["recovery_state"] = "RECOVERY_REQUIRED"
                return x
            updated = self.s.mutate(f"tasks/{safe_id(task['task_id'])}.json", mark)
            if updated.get("recovery_state") == "RECOVERY_REQUIRED":
                event(self.s, "TASK_RECOVERY_REQUIRED", task_id=task["task_id"], session_id=sid)
        for task in distributed:
            if (task.get("owner_session") != sid or task.get("state") not in
                    ("ACCEPTED", "READY", "WAITING_DEPENDENCY", "IN_PROGRESS", "BLOCKED", "PAUSED", "UNDER_REVIEW")):
                continue
            if task.get("recovery_state") == "RECOVERY_REQUIRED": continue
            def fence(x):
                if x.get("owner_session") == sid and x.get("recovery_state") != "RECOVERY_REQUIRED":
                    x["recovery_state"] = "RECOVERY_REQUIRED"
                    x["state"] = "RECOVERY_REQUIRED"
                    x["execution_epoch"] += 1
                return x
            updated = self.s.mutate(f"tasks/registry/{safe_id(task['task_id'])}.json", fence)
            if updated.get("recovery_state") == "RECOVERY_REQUIRED":
                event(self.s, "TASK_RECOVERY_REQUIRED", task_id=task["task_id"], session_id=sid)
        principals = {p["principal"]}
        for tid in incident["tasks"]:
            try: task = self.s.read(f"tasks/{tid}.json")
            except ACPError as exc:
                if exc.code != 3: raise
                task = self.s.read(f"tasks/registry/{tid}.json")
                principals.add(task["assigner_principal"])
            else:
                creator = task.get("creator")
                if not creator: continue
                try:
                    agent = self.s.read(f"agents/registry/{safe_id(creator)}.json")
                    principals.add(agent["os_identity"])
                except ACPError:
                    pass
        for principal in principals:
            key = hashlib.sha256(principal.encode()).hexdigest()
            notification_id = hashlib.sha256((sid + p["runtime_id"] + principal).encode()).hexdigest()
            note = {"notification_id": notification_id, "recipient_principal": principal,
                    "type": "SESSION_LOST", "session_id": sid,
                    "runtime_id": p["runtime_id"], "task_ids": incident["tasks"], "at": utc()}
            try: self.s.publish(f"notifications/{key}/{notification_id}.json", note)
            except ACPError as exc:
                if exc.code != 3: raise

    def notifications(self) -> list[dict]:
        key = hashlib.sha256(identity().encode()).hexdigest()
        return self.s.list(f"notifications/{key}")

    def user_availability(self, value: str | None = None) -> dict:
        principal = identity()
        key = hashlib.sha256(principal.encode()).hexdigest()
        path = f"presence/users/{key}.json"
        if value is None:
            try: return self.s.read(path)
            except ACPError as exc:
                if exc.code != 3: raise
                return {"principal": principal, "availability": "UNKNOWN", "explicit": False}
        if value not in HUMAN_AVAILABILITY: raise ACPError("invalid human availability")
        result = self.s.mutate(path, lambda x: {**x, "principal": principal,
                            "availability": value, "explicit": True, "updated_at": utc()}, create={})
        event(self.s, "USER_AVAILABILITY_CHANGED", principal=principal, availability=value)
        audit(self.s, principal, "presence.user_availability", "ok", value=value)
        return result
