"""Session scoped event replay with a persistent cursor."""
from acp.core import identity
from acp.storage import ACPError, Storage, safe_id

def replay(s: Storage, session_id: str, *, advance: bool = False, limit: int = 100) -> dict:
    if not 1 <= limit <= 1000: raise ACPError("invalid event limit")
    session = s.read(f"sessions/{safe_id(session_id)}.json")
    if session["principal"] != identity(): raise ACPError("event scope denied", 5)
    path = f"messages/cursors/{session_id}.json"
    try: cursor = s.read(path).get("position", "")
    except ACPError as exc:
        if exc.code != 3: raise
        cursor = ""
    records = [e for e in s.list("events") if e.get("session_id") == session_id
               or e.get("agent_id") == session["agent_id"]]
    ordered = sorted(records, key=lambda e: (e.get("at", ""), e["event_id"]))
    selected = [e for e in ordered if e.get("at", "") + ":" + e["event_id"] > cursor][:limit]
    position = (selected[-1]["at"] + ":" + selected[-1]["event_id"]) if selected else cursor
    if advance and selected:
        def change(x):
            if x.get("position", "") > position: raise ACPError("event cursor advanced concurrently", 3)
            x["position"] = position; x["session_id"] = session_id
            return x
        s.mutate(path, change, create={})
    return {"session_id": session_id, "events": selected, "cursor": position,
            "advanced": bool(advance and selected)}
