"""Turn CAS failures into persistent conflicts and notifications."""
from acp.changesets.impact_analyzer import compare
from acp.core import Conflicts, Messenger, audit, event, own_agent
from acp.storage import ACPError, Storage
from .optimistic import safe_write

def controlled_write(s: Storage, workspace_id: str, changeset_id: str, relative: str,
                     expected_sha256: str | None, content: bytes, agent_id: str, fence: int) -> dict:
    try:
        return safe_write(s, workspace_id, changeset_id, relative, expected_sha256, content, agent_id, fence)
    except ACPError as exc:
        if exc.code != 3 or not str(exc).startswith("optimistic conflict"):
            raise
        own_agent(s, agent_id)
        item = s.read(f"changesets/{changeset_id}.json")
        others = []
        for impact in compare(item, s.list("changesets")):
            session = s.read(f"sessions/{impact['other_session']}.json")
            if session["agent_id"] != agent_id: others.append(session["agent_id"])
        parties = sorted(set([agent_id, *others]))
        conflict = Conflicts(s).create(agent_id, "OPTIMISTIC_WRITE", str(exc), parties)
        if len(parties) == 1:
            s.mutate(f"conflicts/{conflict['conflict_id']}.json",
                     lambda x: {**x, "state": "ESCALATION_REQUIRED"})
        Messenger(s).send(agent_id, parties, "CONFLICT_DETECTED",
                          {"conflict_id": conflict["conflict_id"], "file": relative,
                           "changeset_id": changeset_id},
                          idempotency_key="cas-" + conflict["conflict_id"])
        event(s, "CONFLICT_DETECTED", conflict_id=conflict["conflict_id"])
        audit(s, agent_id, "accc.file.cas", "conflict", conflict_id=conflict["conflict_id"])
        raise ACPError(f"optimistic conflict recorded: {conflict['conflict_id']}", 3) from exc
