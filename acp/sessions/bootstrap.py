"""Session start/end bound to OS identity and persistent ACP state."""
import os
import socket
from pathlib import Path

from acp.core import Registry, Messenger, audit, event, identity
from acp.storage import ACPError, Storage, safe_id
from . import lifecycle, recovery
from .context import snapshot

def start(s: Storage, agent_type: str, *, project: str = "", team: str = "",
          role: str = "developer", resume_id: str | None = None,
          case_id: str | None = None) -> dict:
    if not s.doctor()["safe_writes"]: raise ACPError("ACP storage not initialized or unsafe", 4)
    if case_id:
        from acp.development_cases.manager import Cases
        case = Cases(s).require_member(case_id)
        if resume_id:
            existing = s.read(f"sessions/{safe_id(resume_id)}.json")
            if existing["project"] != case["project"] or existing["role"] not in case["members"][identity()]["roles"]:
                raise ACPError("case project or role mismatch", 5)
        elif case["project"] != project or role not in case["members"][identity()]["roles"]:
            raise ACPError("case project or role mismatch", 5)
    sid = resume_id or os.getenv("ACP_SESSION_ID")
    if sid:
        with s.guard("session-start-" + safe_id(sid)):
            session = s.read(f"sessions/{sid}.json")
            if session["principal"] != identity() or session["agent_type"] != agent_type:
                raise ACPError("session identity/provider mismatch", 5)
            if session["status"] in ("SUSPENDED", "STALE", "DISCONNECTED", "OFFLINE"):
                session = recovery.resume(s, sid)
            elif session["status"] == "TERMINATED":
                raise ACPError("terminated session cannot restart", 5)
            elif session["status"] in ("REGISTERED", "AVAILABLE"):
                runtime = session.get("runtime", {})
                if runtime.get("host") != socket.gethostname():
                    raise ACPError("remote runtime may still be active", 5)
                pid = runtime.get("pid")
                if not isinstance(pid, int) or pid < 1: raise ACPError("runtime PID unverified", 5)
                try: os.kill(pid, 0)
                except ProcessLookupError:
                    session = recovery.resume(s, sid, verified_dead=True)
                except PermissionError:
                    raise ACPError("runtime ownership cannot be verified", 5)
                else:
                    if pid != os.getpid(): raise ACPError("session runtime already active", 3)
            else:
                raise ACPError("session cannot start from current state", 5)
            agent = s.read(f"agents/registry/{session['agent_id']}.json")
            if agent["status"] in ("OFFLINE", "STALE"):
                s.mutate(f"agents/registry/{agent['agent_id']}.json",
                         lambda x: {**x, "status": "AVAILABLE"})
    else:
        session = lifecycle.create(s, agent_type, project=project, team=team, role=role)
        Registry(s).register(identity(), agent_type, agent_id=session["agent_id"],
                             session_id=session["session_id"], role=role)
        sid = session["session_id"]
    if case_id:
        from acp.development_cases.manager import Cases
        session = Cases(s).activate_session(case_id, sid)
    active = [w for w in s.list("workspaces") if w.get("session_id") == sid and w["state"] == "ACTIVE"]
    from acp.git.guardian import inspect
    for workspace in active:
        if not inspect(s, workspace["workspace_id"])["valid"]:
            lifecycle.status(s, sid, "QUARANTINED")
            raise ACPError("session worktree failed branch validation", 5)
    lifecycle.status(s, sid, "AVAILABLE")
    Registry(s).heartbeat(session["agent_id"], "AVAILABLE")
    from acp.presence.service import Presence
    Presence(s).online(sid)
    event(s, "SESSION_STARTED", session_id=sid, agent_id=session["agent_id"])
    audit(s, session["agent_id"], "session.start", "ok", session_id=sid)
    return snapshot(s, sid)

def end(s: Storage, session_id: str) -> dict:
    session = s.read(f"sessions/{safe_id(session_id)}.json")
    if session["principal"] != identity(): raise ACPError("session belongs to another principal", 5)
    if session["status"] == "TERMINATED": raise ACPError("session already ended", 3)
    before = snapshot(s, session_id)
    checkpoints = []
    from acp.checkpoints.manager import Checkpoints
    for workspace in s.list("workspaces"):
        if workspace.get("session_id") == session_id and workspace["state"] == "ACTIVE":
            checkpoints.append(Checkpoints(s).create(workspace["workspace_id"], session_id,
                                                      reason="session end"))
    lifecycle.status(s, session_id, "TERMINATED")
    Registry(s).unregister(session["agent_id"])
    from acp.presence.service import Presence
    Presence(s).offline(session_id)
    event(s, "SESSION_ENDED", session_id=session_id, agent_id=session["agent_id"])
    audit(s, session["agent_id"], "session.end", "ok", session_id=session_id)
    return {"session_id": session_id, "pending_messages": len(before["pending_messages"]),
            "tasks": before["tasks"], "checkpoints": checkpoints, "state": "TERMINATED"}
