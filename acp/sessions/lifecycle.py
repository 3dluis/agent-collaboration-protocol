from acp.storage import ACPError, Storage, safe_id, timestamp, utc
from acp.identity.os_identity import resolve
from acp.identity.domain_identity import principal
from acp.identity.agent_identity import normalize
from acp.identity.session_identity import generate
from acp.identity.authorization import require_owner
from .runtime import instance

STATES = {"INITIALIZING", "REGISTERED", "AVAILABLE", "BUSY", "WAITING", "WAITING_MESSAGE",
          "WAITING_DECISION", "WAITING_APPROVAL", "BLOCKED", "REVIEWING", "TESTING", "SUSPENDED",
          "STALE", "OFFLINE", "DISCONNECTED", "RECOVERING", "QUARANTINED", "TERMINATED"}

def create(s: Storage, agent_type: str, *, agent_id: str | None = None, project: str = "", team: str = "",
           role: str = "developer", parent_id: str | None = None, native_id: str | None = None) -> dict:
    from acp.core import ensure_write, uid
    ensure_write(s)
    from acp.roles.access import select
    select(role)
    osid = resolve()
    sid = generate(osid["name"], normalize(agent_type))
    aid = safe_id(agent_id or uid())
    if parent_id:
        parent = s.read(f"sessions/{safe_id(parent_id)}.json")
        require_owner(parent)
    record = {"protocol_version": "1.0", "session_id": sid, "agent_id": aid,
              "agent_type": normalize(agent_type), "principal": principal(osid), "os_identity": osid,
              "developer_id": principal(osid), "responsible_developer": None,
              "responsible_developer_verified": False,
              "project": project, "team": team, "role": role, "parent_id": parent_id,
              "native_session_id": native_id, "status": "REGISTERED", "runtime": instance(),
              "created_at": utc(), "heartbeat_at": utc(), "heartbeat_epoch": timestamp(),
              "checkpoint": {}, "revision": 0}
    s.publish(f"sessions/{sid}.json", record)
    return record

def status(s: Storage, session_id: str, target: str) -> dict:
    if target not in STATES: raise ACPError("invalid session state")
    def change(record):
        require_owner(record)
        if record["status"] == "TERMINATED": raise ACPError("terminated session", 5)
        record["status"] = target
        record["heartbeat_at"] = utc()
        record["heartbeat_epoch"] = timestamp()
        return record
    return s.mutate(f"sessions/{safe_id(session_id)}.json", change)
