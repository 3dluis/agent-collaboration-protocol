"""Atomic hierarchical lease table, serialized by one verified OS mutex."""
import hashlib
import socket
import time
import uuid

from acp.core import audit, own_agent
from acp.concurrency.compatibility import compatible, normalize
from acp.concurrency.fencing import require_fence
from acp.locking.hierarchy import overlaps
from acp.locking.resource_resolver import canonical
from acp.storage import ACPError, Storage, safe_id, utc

class LeaseManager:
    def __init__(self, s: Storage): self.s = s

    def path(self, resource: str) -> str:
        key = canonical(resource)
        return "locks/" + hashlib.sha256(key.encode()).hexdigest() + ".json"

    def _all(self):
        return self.s.list("locks")

    def _owner(self, agent_id: str, session_id: str | None):
        agent = own_agent(self.s, agent_id)
        if session_id and agent["session_id"] != session_id:
            raise ACPError("agent/session mismatch", 5)
        session = self.s.read(f"sessions/{safe_id(agent['session_id'])}.json")
        if session["status"] in ("SUSPENDED", "DISCONNECTED", "STALE", "TERMINATED"):
            raise ACPError("session inactive", 5)
        if time.time() - session.get("heartbeat_epoch", 0) > 90:
            raise ACPError("session heartbeat expired", 5)
        if session["runtime"]["host"] != socket.gethostname():
            raise ACPError("cross-host leases require a trusted clock service", 4)
        return agent, session

    def acquire(self, resources: list[str], agent_id: str, *, session_id: str | None = None,
                task_id: str | None = None, mode: str = "EXCLUSIVE_WRITE", ttl: int = 60) -> list[dict]:
        agent, session = self._owner(agent_id, session_id)
        if not 1 <= ttl <= 3600: raise ACPError("ttl outside 1..3600")
        mode = normalize(mode)
        names = sorted(set(canonical(r) for r in resources))
        if not names: raise ACPError("resource required")
        now = time.time()
        with self.s.guard("accc-lock-table"):
            current = self._all()
            for name in names:
                for lock in current:
                    if not overlaps(name, lock["resource"]): continue
                    for holder_session, holder in lock.get("holders", {}).items():
                        if holder["expires_epoch"] <= now or holder_session == session["session_id"]: continue
                        if not compatible(mode, holder["mode"]):
                            raise ACPError(f"resource conflict: {name} with {lock['resource']}", 3)
            result = []
            for name in names:
                path = self.path(name)
                try: lock = self.s.read(path)
                except ACPError as exc:
                    if exc.code != 3: raise
                    lock = {"resource": name, "holders": {}, "generation": 0, "revision": 0}
                lock["holders"] = {sid: h for sid, h in lock["holders"].items() if h["expires_epoch"] > now}
                lock["generation"] += 1
                fence = lock["generation"]
                lock["holders"][session["session_id"]] = {
                    "lock_id": str(uuid.uuid4()), "agent_id": agent_id, "os_identity": agent["os_identity"],
                    "session_id": session["session_id"], "instance_id": session["runtime"]["instance_id"],
                    "task_id": task_id, "mode": mode, "created_at": utc(), "last_renewed_at": utc(),
                    "expires_epoch": now + ttl, "fence": fence, "state": "ACTIVE"}
                lock["revision"] += 1
                self.s.replace(path, lock)
                result.append(lock)
        audit(self.s, agent_id, "accc.lock.acquire", "ok", resources=names, mode=mode)
        return result

    def validate(self, resource: str, session_id: str, fence: int, *, required_mode: str = "EXCLUSIVE_WRITE") -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["status"] in ("SUSPENDED", "DISCONNECTED", "STALE", "TERMINATED") or time.time() - session.get("heartbeat_epoch", 0) > 90:
            raise ACPError("session no longer has lease authority", 5)
        lock = self.s.read(self.path(resource))
        hold = require_fence(lock, session_id, fence, time.time())
        if hold["mode"] != normalize(required_mode): raise ACPError("insufficient lease mode", 5)
        return hold

    def renew(self, resource: str, agent_id: str, fence: int, ttl: int = 60) -> dict:
        _, session = self._owner(agent_id, None)
        with self.s.guard("accc-lock-table"):
            path = self.path(resource); lock = self.s.read(path)
            hold = require_fence(lock, session["session_id"], fence, time.time())
            if hold["agent_id"] != agent_id: raise ACPError("lease owned by another agent", 5)
            hold["expires_epoch"] = time.time() + ttl; hold["last_renewed_at"] = utc()
            lock["revision"] += 1; self.s.replace(path, lock)
        audit(self.s, agent_id, "accc.lock.renew", "ok", resource=resource, fence=fence)
        return lock

    def release(self, resource: str, agent_id: str, fence: int) -> dict:
        _, session = self._owner(agent_id, None)
        with self.s.guard("accc-lock-table"):
            path = self.path(resource); lock = self.s.read(path)
            hold = require_fence(lock, session["session_id"], fence, time.time())
            if hold["agent_id"] != agent_id: raise ACPError("lease owned by another agent", 5)
            del lock["holders"][session["session_id"]]
            lock["revision"] += 1; self.s.replace(path, lock)
        audit(self.s, agent_id, "accc.lock.release", "ok", resource=resource, fence=fence)
        return lock

    def status(self, resource: str) -> dict:
        return self.s.read(self.path(resource))
