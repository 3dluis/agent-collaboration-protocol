from acp.changesets.impact_analyzer import compare
from acp.core import Conflicts, Messenger, event
from acp.storage import Storage

def detect_impact(s: Storage, candidate: dict) -> list[dict]:
    impacts = compare(candidate, s.list("changesets"))
    if not impacts: return []
    author = s.read(f"sessions/{candidate['session_id']}.json")["agent_id"]
    for impact in impacts:
        other = s.read(f"sessions/{impact['other_session']}.json")["agent_id"]
        conflict = Conflicts(s).create(author, "CHANGE_IMPACT", "overlapping change intent", [author, other])
        impact["conflict_id"] = conflict["conflict_id"]
        event(s, "CHANGE_IMPACT_DETECTED", conflict_id=conflict["conflict_id"])
        if other != author:
            Messenger(s).send(author, [other], "CONFLICT_DETECTED", impact,
                              idempotency_key="impact-" + conflict["conflict_id"])
    return impacts
