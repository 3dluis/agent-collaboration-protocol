"""Versioned impact declaration for a task-owned workspace."""
import hashlib
import json
import uuid

from acp.core import audit, event
from acp.identity.authorization import require_owner
from acp.locking.resource_resolver import canonical
from acp.storage import ACPError, Storage, safe_id, utc

FIELDS = {"files", "directories", "symbols", "database_objects", "api_contracts", "dependencies",
          "migrations", "configurations", "tests"}

def resources(impact: dict) -> list[str]:
    if set(impact) - FIELDS: raise ACPError("unknown impact field")
    kinds = {"files": "file", "directories": "dir", "symbols": "symbol", "database_objects": "database",
             "api_contracts": "contract", "dependencies": "module", "migrations": "migration",
             "configurations": "config", "tests": "file"}
    return sorted(set(canonical(f"{kinds[field]}:{item}") for field, values in impact.items()
                      for item in values))

class Manifests:
    def __init__(self, s: Storage): self.s = s

    def propose(self, session_id: str, task_id: str, workspace_id: str, objective: str,
                impact: dict, breaking: bool = False) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        require_owner(session)
        from acp.workspace.manager import WorkspaceManager
        WorkspaceManager(self.s).validate(workspace_id, session_id)
        from acp.tasks.lookup import owned
        task, distributed = owned(self.s, task_id, session, for_write=True)
        rid = resources(impact)
        if not rid or not objective.strip(): raise ACPError("objective and impact required")
        if distributed:
            from acp.locking.hierarchy import covers
            if not task["resources"] or any(not any(covers(scope, item) for scope in task["resources"])
                                                for item in rid):
                raise ACPError("changeset exceeds declared task resources", 5)
            if task.get("case_id"):
                from acp.development_cases.manager import Cases
                case = Cases(self.s).read(task["case_id"])
                if any(not any(covers(scope, item) for scope in case["resources"])
                       for item in rid):
                    raise ACPError("changeset exceeds case resources", 5)
        cid = str(uuid.uuid4())
        record = {"changeset_id": cid, "session_id": session_id, "task_id": task_id,
                  "workspace_id": workspace_id, "objective": objective, "impact": impact, "resources": rid,
                  "case_id": task.get("case_id") if distributed else None,
                  "breaking": bool(breaking), "state": "PROPOSED", "version": 1,
                  "created_at": utc(), "revision": 0}
        self.s.publish(f"changesets/{cid}.json", record)
        audit(self.s, session["agent_id"], "accc.changeset.propose", "ok", changeset_id=cid)
        event(self.s, "CHANGE_INTENT_PUBLISHED", changeset_id=cid)
        return record

    def expand(self, changeset_id: str, session_id: str, impact: dict) -> dict:
        additions = resources(impact)
        def change(record):
            if record["session_id"] != session_id: raise ACPError("changeset not owned by session", 5)
            session = self.s.read(f"sessions/{safe_id(session_id)}.json"); require_owner(session)
            if record.get("case_id"):
                from acp.tasks.lookup import owned
                from acp.locking.hierarchy import covers
                task, _ = owned(self.s, record["task_id"], session, for_write=True)
                from acp.development_cases.manager import Cases
                case = Cases(self.s).read(record["case_id"])
                if any(not any(covers(scope, item) for scope in task["resources"])
                       or not any(covers(scope, item) for scope in case["resources"])
                       for item in additions):
                    raise ACPError("changeset expansion exceeds case or task resources", 5)
            for field, values in impact.items():
                record["impact"].setdefault(field, [])
                record["impact"][field] = sorted(set(record["impact"][field]) | set(values))
            record["resources"] = sorted(set(record["resources"]) | set(additions))
            record["version"] += 1
            return record
        return self.s.mutate(f"changesets/{safe_id(changeset_id)}.json", change)

    def list(self) -> list[dict]: return self.s.list("changesets")
