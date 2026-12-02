from acp.storage import ACPError, Storage, safe_id, timestamp, utc
from acp.identity.authorization import require_owner
from .runtime import instance

def resume(s: Storage, session_id: str, max_age: int = 90, *, verified_dead: bool = False) -> dict:
    def change(record):
        require_owner(record)
        if record["status"] == "TERMINATED": raise ACPError("terminated session", 5)
        if (not verified_dead and record["status"] not in ("SUSPENDED", "STALE", "DISCONNECTED", "OFFLINE")
                and timestamp() - record["heartbeat_epoch"] <= max_age):
            raise ACPError("session already active", 3)
        record["status"] = "RECOVERING"
        record["runtime"] = instance()
        record["resumed_at"] = utc()
        record["heartbeat_epoch"] = timestamp()
        return record
    return s.mutate(f"sessions/{safe_id(session_id)}.json", change)
