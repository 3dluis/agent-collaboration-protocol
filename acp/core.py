"""Protocol services. Incoming agent content is always treated as data."""
from __future__ import annotations

import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import uuid
import random

from . import VERSION
from .storage import ACPError, Storage, digest, safe_id, timestamp, utc

STATES = {"ONLINE", "AVAILABLE", "BUSY", "WAITING", "BLOCKED", "REVIEWING", "OFFLINE", "STALE"}
TYPES = set("AGENT_JOIN AGENT_LEAVE HEARTBEAT ANNOUNCEMENT QUERY RESPONSE ACKNOWLEDGMENT TASK_REQUEST TASK_ASSIGNMENT TASK_ACCEPTED TASK_REJECTED TASK_PROGRESS TASK_COMPLETED TASK_BLOCKED RESOURCE_LOCK_REQUEST RESOURCE_LOCK_RELEASED DEPENDENCY_QUERY DEPENDENCY_RESPONSE CONTRACT_UPDATE CONTEXT_UPDATE REVIEW_REQUEST REVIEW_RESULT CONFLICT_DETECTED CONFLICT_PROPOSAL DECISION_PROPOSAL DECISION_APPROVED HELP_REQUEST HUMAN_ESCALATION ERROR".split())
MESSAGE_FIELDS = {"protocol_version", "message_id", "correlation_id", "causation_id", "thread_id", "sender",
                  "recipients", "message_type", "priority", "created_at", "expires_at", "requires_ack",
                  "task_id", "payload", "references", "security_classification", "idempotency_key"}

def validate_message(m: dict) -> None:
    if not isinstance(m, dict) or not MESSAGE_FIELDS <= m.keys(): raise ACPError("incomplete message")
    if m["protocol_version"].split(".")[0] != VERSION.split(".")[0]: raise ACPError("incompatible message version")
    for field in ("message_id", "correlation_id", "thread_id"):
        try: uuid.UUID(m[field])
        except (ValueError, TypeError, AttributeError): raise ACPError("invalid message UUID")
    if m["causation_id"] is not None:
        try: uuid.UUID(m["causation_id"])
        except (ValueError, TypeError, AttributeError): raise ACPError("invalid causation UUID")
    if not isinstance(m["recipients"], list) or not m["recipients"] or not all(isinstance(x, str) for x in m["recipients"]):
        raise ACPError("invalid recipients")
    if not isinstance(m["payload"], dict) or not isinstance(m["references"], list): raise ACPError("invalid message content")
    if not isinstance(m["priority"], int) or not 0 <= m["priority"] <= 9: raise ACPError("invalid priority")
    if not isinstance(m["requires_ack"], bool): raise ACPError("invalid requires_ack")
    if m["message_type"] not in TYPES and not re.fullmatch(r"X_[A-Z0-9_]{1,64}", m["message_type"]):
        raise ACPError("invalid message type")
TRANSITIONS = {
    "PENDING": {"ASSIGNED", "CANCELLED"}, "ASSIGNED": {"IN_PROGRESS", "PENDING", "BLOCKED", "WAITING_DECISION", "SUSPENDED", "CANCELLED"},
    "IN_PROGRESS": {"REVIEW", "BLOCKED", "WAITING_DECISION", "SUSPENDED", "FAILED", "CANCELLED"}, "REVIEW": {"COMPLETED", "IN_PROGRESS", "SUSPENDED", "FAILED"},
    "BLOCKED": {"IN_PROGRESS", "FAILED", "CANCELLED"}, "FAILED": {"PENDING", "CANCELLED"},
    "WAITING_DECISION": {"IN_PROGRESS", "CANCELLED", "FAILED"},
    "SUSPENDED": {"ASSIGNED", "IN_PROGRESS", "REVIEW", "CANCELLED"},
    "COMPLETED": set(), "CANCELLED": set(),
}

def identity() -> str:
    from .identity.domain_identity import principal
    from .identity.os_identity import resolve
    return principal(resolve())

def uid() -> str:
    return str(uuid.uuid4())

def ensure_write(s: Storage):
    report = s.doctor()
    if not report["safe_writes"]:
        raise ACPError("unsafe storage: " + ", ".join(report["problems"]), 4)

def audit(s: Storage, actor: str, operation: str, result: str, **details) -> dict:
    try:
        agent = s.read(f"agents/registry/{safe_id(actor)}.json")
        session = s.read(f"sessions/{safe_id(agent['session_id'])}.json")
        attribution = {"agent_id": actor, "session_id": agent["session_id"],
                       "instance_id": session.get("runtime", {}).get("instance_id"),
                       "developer_id": agent["developer_id"]}
    except ACPError:
        attribution = {"agent_id": actor, "session_id": None, "instance_id": None,
                       "developer_id": identity()}
    event = {"event_id": uid(), "at": utc(), "actor": actor, "developer_identity": identity(),
             "operation": operation, "result": result, "details": details, **attribution}
    event["hash"] = digest(event)
    s.publish(f"audit/{event['event_id']}.json", event)
    return event

def event(s: Storage, kind: str, **data) -> dict:
    obj = {"event_id": uid(), "at": utc(), "type": kind, **data}
    s.publish(f"events/{obj['event_id']}.json", obj)
    return obj

def own_agent(s: Storage, agent_id: str) -> dict:
    a = s.read(f"agents/registry/{safe_id(agent_id)}.json")
    if a["os_identity"] != identity():
        raise ACPError("agent belongs to another OS identity", 5)
    if a["status"] in ("OFFLINE", "STALE"):
        raise ACPError("agent is offline", 5)
    return a

class Registry:
    def __init__(self, s: Storage): self.s = s

    def register(self, developer: str, provider: str, *, agent_id: str | None = None,
                 session_id: str | None = None, parent_id: str | None = None, model: str = "",
                 role: str = "developer", capabilities: list[str] | None = None,
                 specialties: list[str] | None = None) -> dict:
        ensure_write(self.s)
        from acp.roles.access import select
        select(role)
        from .sessions.lifecycle import create as create_session
        from .identity.os_identity import resolve as os_resolve
        osid = os_resolve()
        if developer not in (osid["name"], identity()):
            raise ACPError("developer differs from authenticated process", 5)
        aid = safe_id(agent_id or uid())
        session = create_session(self.s, provider, agent_id=aid, role=role) if session_id is None else self.s.read(f"sessions/{safe_id(session_id)}.json")
        sid = session["session_id"]
        if session["agent_id"] != aid or session["principal"] != identity():
            raise ACPError("session ownership mismatch", 5)
        if session["role"] != role:
            raise ACPError("agent role differs from session role", 5)
        if parent_id:
            parent = own_agent(self.s, parent_id)
            if session.get("parent_id") != parent["session_id"]:
                raise ACPError("parent agent/session relationship mismatch", 5)
        git = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True)
        obj = {"protocol_version": VERSION, "agent_id": aid, "developer_id": identity(),
               "session_id": sid, "parent_id": parent_id, "provider": provider, "model": model,
               "host": os.uname().nodename if hasattr(os, "uname") else os.getenv("COMPUTERNAME", "unknown"),
               "project": str(Path.cwd().resolve()), "branch": git.stdout.strip() if git.returncode == 0 else "",
               "worktree": str(Path.cwd().resolve()), "role": role, "capabilities": capabilities or [],
               "specialties": specialties or [], "registered_at": utc(), "last_heartbeat": utc(),
               "heartbeat_epoch": timestamp(), "status": "ONLINE", "os_identity": identity()}
        self.s.publish(f"agents/registry/{aid}.json", obj)
        audit(self.s, aid, "agent.register", "ok", session_id=sid)
        return obj

    def heartbeat(self, agent_id: str, status: str = "AVAILABLE") -> dict:
        if status not in STATES - {"STALE", "OFFLINE"}: raise ACPError("invalid status")
        own_agent(self.s, agent_id)
        obj = self.s.mutate(f"agents/registry/{safe_id(agent_id)}.json",
                            lambda a: {**a, "status": status, "last_heartbeat": utc(), "heartbeat_epoch": timestamp()})
        session_path = f"sessions/{safe_id(obj['session_id'])}.json"
        self.s.mutate(session_path, lambda record: {**record, "heartbeat_at": utc(),
                                                    "heartbeat_epoch": timestamp()})
        return obj

    def unregister(self, agent_id: str) -> dict:
        own_agent(self.s, agent_id)
        obj = self.s.mutate(f"agents/registry/{safe_id(agent_id)}.json", lambda a: {**a, "status": "OFFLINE"})
        audit(self.s, agent_id, "agent.unregister", "ok")
        return obj

    def list(self, max_age: int = 90) -> list[dict]:
        agents = self.s.list("agents/registry")
        for a in agents:
            if a["status"] != "OFFLINE" and timestamp() - a.get("heartbeat_epoch", 0) > max_age:
                a["status"] = "STALE"
        return agents

class Messenger:
    def __init__(self, s: Storage): self.s = s

    def send(self, sender: str, recipients: list[str], message_type: str, payload: dict,
             *, priority: int = 5, correlation_id: str | None = None, causation_id: str | None = None,
             thread_id: str | None = None, task_id: str | None = None, requires_ack: bool = True,
             expires_at: str | None = None, references: list[dict] | None = None,
             security_classification: str = "INTERNAL", idempotency_key: str | None = None,
             broadcast: bool = False, original_recipients: dict | None = None) -> dict:
        ensure_write(self.s)
        own_agent(self.s, sender)
        if message_type not in TYPES and not re.fullmatch(r"X_[A-Z0-9_]{1,64}", message_type):
            raise ACPError("invalid message type")
        if not isinstance(payload, dict) or not 0 <= priority <= 9:
            raise ACPError("invalid message payload or priority")
        if security_classification not in ("PUBLIC", "INTERNAL", "CONFIDENTIAL"):
            raise ACPError("invalid classification")
        if broadcast:
            recipients = [a["agent_id"] for a in Registry(self.s).list() if a["agent_id"] != sender]
        recipients = sorted(set(safe_id(r) for r in recipients))
        if not recipients:
            raise ACPError("at least one recipient required")
        for r in recipients:
            self.s.read(f"agents/registry/{r}.json")
        idem = safe_id(idempotency_key or uid())
        key = hashlib.sha256((sender + ":" + idem).encode()).hexdigest()
        with self.s.guard("idem-" + key[:24]):
            marker = f"messages/processing/{key}.json"
            try:
                old = self.s.read(marker)
                return self.s.read(old["message_path"])
            except ACPError as exc:
                if exc.code != 3: raise
            rate_path = f"messages/processing/rate-{safe_id(sender)}.json"
            def rate_change(state):
                recent = [t for t in state.get("recent", []) if timestamp() - t < 60]
                if len(recent) >= 120: raise ACPError("message rate limit exceeded", 3)
                recent.append(timestamp())
                return {"recent": recent}
            self.s.mutate(rate_path, rate_change, create={"recent": []})
            mid = uid()
            obj = {"protocol_version": VERSION, "message_id": mid,
                   "correlation_id": correlation_id or mid, "causation_id": causation_id,
                   "thread_id": thread_id or mid, "sender": sender, "recipients": recipients,
                   "message_type": message_type, "priority": priority, "created_at": utc(),
                   "expires_at": expires_at, "requires_ack": requires_ack, "task_id": task_id,
                   "payload": payload, "references": references or [],
                   "security_classification": security_classification, "idempotency_key": idem,
                   "original_recipients": original_recipients or {"agents": recipients}}
            validate_message(obj)
            if len(json.dumps(obj).encode()) > 65536: raise ACPError("message exceeds 64 KiB")
            path = f"messages/{'broadcast' if broadcast else 'inbox'}/{mid}.json"
            self.s.publish(path, obj)
            self.s.publish(marker, {"message_path": path, "message_id": mid})
        audit(self.s, sender, "message.send", "ok", message_id=mid, recipients=recipients)
        event(self.s, "MESSAGE_SENT", message_id=mid, sender=sender)
        return obj

    def sweep_expired(self) -> int:
        from datetime import datetime, timezone
        count = 0
        for folder in ("messages/inbox", "messages/broadcast"):
            for m in self.s.list(folder):
                expiry = m.get("expires_at")
                if not expiry: continue
                try:
                    expired = datetime.fromisoformat(expiry.replace("Z", "+00:00")) <= datetime.now(timezone.utc)
                except ValueError:
                    expired = True
                if expired:
                    try:
                        self.s.publish(f"messages/dead-letter/{m['message_id']}.json",
                                       {"message_id": m["message_id"], "reason": "expired", "at": utc(),
                                        "original_path": f"{folder}/{m['message_id']}.json"})
                        count += 1
                    except ACPError as exc:
                        if exc.code != 3: raise
        return count

    def inbox(self, recipient: str, *, include_ack: bool = False) -> list[dict]:
        own_agent(self.s, recipient)
        found = []
        from datetime import datetime, timezone
        for folder in ("messages/inbox", "messages/broadcast"):
            for m in self.s.list(folder):
                try: validate_message(m)
                except (ACPError, AttributeError, TypeError): continue
                if recipient not in m.get("recipients", []): continue
                if m.get("expires_at"):
                    try:
                        if datetime.fromisoformat(m["expires_at"].replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                            continue
                    except ValueError: continue
                ack_path = f"messages/acknowledgments/{m['message_id']}-{recipient}.json"
                try:
                    ack = self.s.read(ack_path)
                except ACPError as exc:
                    if exc.code != 3: raise
                    ack = {}
                if include_ack or not ack.get("processed_at"): found.append(m)
        return sorted(found, key=lambda m: (-m["priority"], m["created_at"], m["message_id"]))

    def ack(self, recipient: str, message_id: str, processed: bool = False) -> dict:
        own_agent(self.s, recipient)
        safe_id(message_id)
        candidates = [f"messages/inbox/{message_id}.json", f"messages/broadcast/{message_id}.json"]
        m = None
        for p in candidates:
            try:
                m = self.s.read(p); break
            except ACPError as exc:
                if exc.code != 3: raise
        if m is None or recipient not in m["recipients"]: raise ACPError("message not addressed to agent", 5)
        path = f"messages/acknowledgments/{message_id}-{recipient}.json"
        def change(a):
            a["received_at"] = a.get("received_at") or utc()
            if processed: a["processed_at"] = utc()
            return a
        return self.s.mutate(path, change, create={"message_id": message_id, "recipient": recipient})

class Tasks:
    def __init__(self, s: Storage): self.s = s

    def create(self, creator: str, title: str, *, dependencies: list[str] | None = None,
               priority: int = 5, acceptance: str = "", impact: str = "", parent_id: str | None = None) -> dict:
        own_agent(self.s, creator)
        if not title.strip(): raise ACPError("title required")
        tid = uid()
        deps = [safe_id(d) for d in (dependencies or [])]
        for d in deps: self.s.read(f"tasks/{d}.json")
        obj = {"task_id": tid, "title": title, "creator": creator, "owner": None,
               "state": "PENDING", "dependencies": deps, "priority": priority, "acceptance": acceptance,
               "impact": impact, "parent_id": parent_id, "progress": 0, "evidence": [], "revision": 0,
               "created_at": utc(), "updated_at": utc()}
        self.s.publish(f"tasks/{tid}.json", obj)
        audit(self.s, creator, "task.create", "ok", task_id=tid)
        return obj

    def update(self, task_id: str, actor: str, state: str | None = None, **fields) -> dict:
        own_agent(self.s, actor)
        def change(t):
            if t["owner"] not in (None, actor) and t["creator"] != actor:
                raise ACPError("task owned by another agent", 5)
            target = state or t["state"]
            if target != t["state"] and target not in TRANSITIONS[t["state"]]:
                raise ACPError("invalid task transition")
            if target in ("IN_PROGRESS", "REVIEW", "COMPLETED") and not t["owner"]:
                raise ACPError("task requires owner")
            if target == "COMPLETED" and not fields.get("evidence", t["evidence"]):
                raise ACPError("completion requires evidence")
            if target == "SUSPENDED":
                raise ACPError("use checkpoint-backed change preemption", 5)
            if target == "COMPLETED":
                from acp.qa.gates import require
                require(self.s, {**t, **fields}, "done")
            t.update({k: v for k, v in fields.items() if k in ("progress", "evidence", "blocker", "review_id", "commit", "notes", "decision_id")})
            t["state"] = target; t["updated_at"] = utc()
            return t
        result = self.s.mutate(f"tasks/{safe_id(task_id)}.json", change)
        audit(self.s, actor, "task.update", "ok", task_id=task_id, state=result["state"])
        return result

    def claim(self, task_id: str, agent_id: str) -> dict:
        own_agent(self.s, agent_id)
        def change(t):
            if t["state"] != "PENDING": raise ACPError("task unavailable", 3)
            for dep in t["dependencies"]:
                if self.s.read(f"tasks/{dep}.json")["state"] != "COMPLETED":
                    raise ACPError("dependency incomplete", 3)
            from acp.qa.gates import require
            require(self.s, t, "ready")
            t["owner"] = agent_id; t["state"] = "ASSIGNED"; t["updated_at"] = utc()
            return t
        result = self.s.mutate(f"tasks/{safe_id(task_id)}.json", change)
        audit(self.s, agent_id, "task.claim", "ok", task_id=task_id)
        return result

    def assign(self, task_id: str, actor: str, target: str) -> dict:
        own_agent(self.s, actor); self.s.read(f"agents/registry/{safe_id(target)}.json")
        def change(t):
            if t["creator"] != actor and t["owner"] != actor: raise ACPError("not task authority", 5)
            if t["state"] not in ("PENDING", "ASSIGNED", "BLOCKED"):
                raise ACPError("task cannot be reassigned")
            t["owner"] = target; t["state"] = "ASSIGNED"; t["updated_at"] = utc()
            return t
        return self.s.mutate(f"tasks/{safe_id(task_id)}.json", change)

class Locks:
    """Compatibility facade over ACCC hierarchical leases."""
    def __init__(self, s: Storage): self.s = s

    def _path(self, resource: str) -> str:
        from .locking.lease_manager import LeaseManager
        return LeaseManager(self.s).path(resource)

    def acquire(self, resource: str, owner: str, *, mode: str = "exclusive", ttl: int = 60) -> dict:
        from .locking.lease_manager import LeaseManager
        return LeaseManager(self.s).acquire([resource], owner, mode=mode, ttl=ttl)[0]

    def renew(self, resource: str, owner: str, fence: int, ttl: int = 60) -> dict:
        from .locking.lease_manager import LeaseManager
        return LeaseManager(self.s).renew(resource, owner, fence, ttl)

    def release(self, resource: str, owner: str, fence: int) -> dict:
        from .locking.lease_manager import LeaseManager
        return LeaseManager(self.s).release(resource, owner, fence)

    def acquire_many(self, resources: list[str], owner: str, ttl: int = 60) -> list[dict]:
        from .locking.lease_manager import LeaseManager
        return LeaseManager(self.s).acquire(resources, owner, ttl=ttl)

class Context:
    def __init__(self, s: Storage): self.s = s

    def publish(self, actor: str, kind: str, title: str, content: str, *, references: list[dict] | None = None) -> dict:
        own_agent(self.s, actor)
        if kind not in ("decision", "contract", "convention", "schema", "dependency", "risk", "test", "reference", "status"):
            raise ACPError("invalid context kind")
        cid = uid()
        obj = {"context_id": cid, "kind": kind, "title": title, "content": content,
               "author": actor, "references": references or [], "hash": hashlib.sha256(content.encode()).hexdigest(),
               "version": 1, "updated_at": utc()}
        self.s.publish(f"context/{cid}.json", obj)
        self.s.publish(f"context/index/{cid}.json", {k: v for k, v in obj.items() if k != "content"})
        event(self.s, "CONTEXT_PUBLISHED", context_id=cid)
        return obj

    def search(self, query: str) -> list[dict]:
        q = query.lower()
        return [obj for obj in self.s.list("context/index")
                if q in (obj["title"] + " " + obj["kind"]).lower()]

class Reviews:
    def __init__(self, s: Storage): self.s = s

    def request(self, author: str, subject: str, revision_hash: str, reviewer: str | None = None) -> dict:
        own_agent(self.s, author)
        if reviewer == author: raise ACPError("author cannot review own work")
        if reviewer is None:
            options = [a for a in Registry(self.s).list() if a["agent_id"] != author and a["status"] == "AVAILABLE"]
            reviewer = options[0]["agent_id"] if options else None
        rid = uid()
        obj = {"review_id": rid, "author": author, "reviewer": reviewer, "subject": subject,
               "revision_hash": revision_hash, "status": "REQUESTED", "created_at": utc(), "revision": 0}
        self.s.publish(f"reviews/{rid}.json", obj)
        return obj

    def submit(self, review_id: str, reviewer: str, verdict: str, current_hash: str, notes: str = "") -> dict:
        own_agent(self.s, reviewer)
        if verdict not in ("APPROVED", "CHANGES_REQUESTED"): raise ACPError("invalid verdict")
        def change(r):
            if r["reviewer"] != reviewer: raise ACPError("not assigned reviewer", 5)
            if current_hash != r["revision_hash"]: raise ACPError("revision changed; review invalid", 3)
            r.update(status=verdict, notes=notes, reviewed_at=utc(), human_approval=False)
            return r
        return self.s.mutate(f"reviews/{safe_id(review_id)}.json", change)

    def verify(self, review_id: str, current_hash: str) -> dict:
        r = self.s.read(f"reviews/{safe_id(review_id)}.json")
        return {"review_id": review_id, "valid": r["status"] == "APPROVED" and
                r["revision_hash"] == current_hash, "human_approval": bool(r.get("human_approval", False))}

class Conflicts:
    def __init__(self, s: Storage): self.s = s

    def create(self, actor: str, kind: str, description: str, parties: list[str]) -> dict:
        own_agent(self.s, actor)
        cid = uid()
        obj = {"conflict_id": cid, "kind": kind, "description": description, "parties": parties,
               "proposals": [], "state": "OPEN", "created_at": utc(), "revision": 0}
        self.s.publish(f"conflicts/{cid}.json", obj)
        return obj

    def resolve(self, conflict_id: str, actor: str, proposal: str, *, human_approved: bool = False) -> dict:
        own_agent(self.s, actor)
        if human_approved:
            raise ACPError("human approval requires external attestation", 5)
        def change(c):
            if actor not in c["parties"]: raise ACPError("not a conflict party", 5)
            c["proposals"].append({"actor": actor, "proposal": proposal, "at": utc()})
            agree = all(any(p["actor"] == party and p["proposal"] == proposal for p in c["proposals"]) for party in c["parties"])
            if agree or human_approved:
                c["state"] = "RESOLVED"; c["resolution"] = proposal
                c["human_approved"] = human_approved
            return c
        return self.s.mutate(f"conflicts/{safe_id(conflict_id)}.json", change)

class GitCoordinator:
    def __init__(self, s: Storage): self.s = s

    def status(self) -> dict:
        def run(*args):
            p = subprocess.run(["git", *args], capture_output=True, text=True)
            return {"exit": p.returncode, "stdout": p.stdout.strip(), "stderr": p.stderr.strip()}
        return {"branch": run("branch", "--show-current"), "head": run("rev-parse", "HEAD"),
                "changes": run("status", "--porcelain"), "worktrees": run("worktree", "list", "--porcelain")}

    def conflicts(self) -> list[str]:
        p = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"], capture_output=True, text=True)
        if p.returncode: raise ACPError(p.stderr.strip())
        return p.stdout.splitlines()

    def worktree(self, path: str, branch: str, base: str = "HEAD") -> dict:
        if not Path(path).is_absolute(): raise ACPError("worktree path must be absolute")
        if not re.fullmatch(r"[A-Za-z0-9_./-]{1,128}", branch): raise ACPError("invalid branch")
        p = subprocess.run(["git", "worktree", "add", "-b", branch, path, base], capture_output=True, text=True)
        if p.returncode: raise ACPError(p.stderr.strip(), 3)
        return {"path": path, "branch": branch, "base": base}
