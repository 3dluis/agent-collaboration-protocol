from acp.storage import ACPError, Storage
from .session_identity import short

def resolve(s: Storage, identifier: str) -> dict:
    matches = [x for x in s.list("sessions") if x["session_id"] == identifier or
               (len(identifier) >= 8 and short(x["session_id"], len(identifier)) == identifier)]
    if len(matches) != 1:
        raise ACPError("session identifier missing or ambiguous", 3)
    return matches[0]
