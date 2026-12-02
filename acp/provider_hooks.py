"""Shared provider lifecycle adapter. Native IDs are metadata, never credentials."""
import hashlib
from pathlib import Path

from acp.core import Registry, identity
from acp.sessions.lifecycle import create, status
from acp.sessions.recovery import resume
from acp.storage import ACPError, Storage, safe_id, timestamp

def handle(provider: str, native: str, event_name: str, source: str = "startup") -> str:
    if provider not in ("CLAUDE", "COPILOT"):
        raise ACPError("unsupported hook provider")
    if not isinstance(native, str) or not native or len(native) > 256:
        raise ACPError("provider hook missing native session ID")
    if event_name not in ("start", "end"):
        raise ACPError("unsupported provider event")
    s = Storage()
    report = s.doctor() if s.root.exists() else s.init()
    if not report["safe_writes"]: raise ACPError("unsafe ACP storage", 4)
    key = hashlib.sha256((provider + ":" + native).encode()).hexdigest()
    index = f"sessions/native-index/{key}.json"
    with s.guard("native-" + key[:24]):
        try:
            mapping = s.read(index)
            if mapping["principal"] != identity():
                raise ACPError("native session belongs to another principal", 5)
            sid = mapping["session_id"]
        except ACPError as exc:
            if exc.code != 3 or event_name == "end": raise
            session = create(s, provider, project=str(Path.cwd().resolve()), native_id=native)
            Registry(s).register(identity(), provider, agent_id=session["agent_id"], session_id=session["session_id"])
            sid = session["session_id"]
            s.publish(index, {"native_id": native, "principal": identity(), "session_id": sid})
        if event_name == "end":
            status(s, sid, "SUSPENDED")
        else:
            current = s.read(f"sessions/{safe_id(sid)}.json")
            if (current["status"] in ("SUSPENDED", "STALE", "DISCONNECTED")
                    or (source == "resume" and timestamp() - current.get("heartbeat_epoch", 0) > 90)):
                resume(s, sid)
            else:
                status(s, sid, "AVAILABLE")
    return sid
