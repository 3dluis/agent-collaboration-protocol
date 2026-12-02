from acp.storage import Storage, safe_id, utc
from acp.identity.authorization import require_owner

def save(s: Storage, session_id: str, data: dict) -> dict:
    def change(record):
        require_owner(record)
        record["checkpoint"] = data
        record["checkpoint_at"] = utc()
        return record
    return s.mutate(f"sessions/{safe_id(session_id)}.json", change)
