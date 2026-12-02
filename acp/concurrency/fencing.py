"""Validate lease generations at the protected operation."""
from acp.storage import ACPError

def require_fence(lock: dict, session_id: str, token: int, now: float) -> dict:
    holder = lock.get("holders", {}).get(session_id)
    if not holder or holder["fence"] != token or holder["expires_epoch"] <= now:
        raise ACPError("stale or missing fencing token", 3)
    return holder
