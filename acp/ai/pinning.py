"""Session-scoped AI resource pins with revocation-at-use validation."""
from __future__ import annotations

from pathlib import Path

from acp.ai.resources import AIResources
from acp.core import audit, identity
from acp.roles.access import authorize
from acp.storage import ACPError, Storage, digest, safe_id, utc

USABLE = {"PUBLISHED", "ACTIVE"}


class ResourcePins:
    def __init__(self, s: Storage, repo: Path):
        self.s, self.registry = s, AIResources(s, repo)

    def _session(self, session_id: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in (
                "STALE", "OFFLINE", "DISCONNECTED", "TERMINATED", "QUARANTINED"):
            raise ACPError("AI pin session invalid", 5)
        return session

    def _closure(self, resource_ids: list[str]) -> dict[str, dict]:
        if not isinstance(resource_ids, list) or not resource_ids:
            raise ACPError("at least one AI resource required")
        result: dict[str, dict] = {}
        visiting = set()
        def visit(resource_id: str) -> None:
            resource_id = safe_id(resource_id)
            if resource_id in visiting: raise ACPError("AI resource dependency cycle", 5)
            if resource_id in result: return
            visiting.add(resource_id)
            resource = self.registry.inspect(resource_id)
            if resource["state"] not in USABLE:
                raise ACPError("AI resource is not published and active", 5)
            for dependency in resource["dependencies"]: visit(dependency)
            result[resource_id] = {"resource_id": resource_id, "kind": resource["kind"],
                                   "version": resource["version"], "sha256": resource["sha256"],
                                   "dependencies": sorted(resource["dependencies"])}
            visiting.remove(resource_id)
        for resource_id in resource_ids: visit(resource_id)
        return {key: result[key] for key in sorted(result)}

    def pin(self, session_id: str, resource_ids: list[str]) -> dict:
        session = self._session(session_id)
        roots = sorted({safe_id(x) for x in resource_ids})
        resources = self._closure(roots)
        record = {"schema_version": 1, "session_id": session_id, "principal": identity(),
                  "repo": str(self.registry.repo),
                  "roots": roots, "resources": resources, "created_at": utc()}
        record["sha256"] = digest({"session_id": session_id, "principal": identity(),
                                   "repo": record["repo"], "roots": roots, "resources": resources})
        path = f"consistency/ai-pins/{safe_id(session_id)}.json"
        with self.s.guard("ai-session-pin-" + session_id):
            try:
                existing = self.s.read(path)
            except ACPError as exc:
                if exc.code != 3: raise
                self.s.publish(path, record)
            else:
                if (existing.get("sha256") != record["sha256"]
                        or existing.get("principal") != identity()):
                    raise ACPError("session AI resource pins already fixed", 5)
                record = existing
        audit(self.s, session["agent_id"], "ai.resource.pin", "ok", session_id=session_id)
        return record

    def inspect(self, session_id: str) -> dict:
        self._session(session_id)
        return self.s.read(f"consistency/ai-pins/{safe_id(session_id)}.json")

    def validate(self, session_id: str, resource_id: str | None = None) -> dict:
        self._session(session_id)
        record = self.inspect(session_id)
        if (record["session_id"] != session_id or record["principal"] != identity()
                or record["repo"] != str(self.registry.repo)
                or record["sha256"] != digest({"session_id": record["session_id"],
                                                 "principal": record["principal"],
                                                 "repo": record["repo"],
                                                 "roots": record["roots"],
                                                 "resources": record["resources"]})):
            raise ACPError("AI resource pin integrity failed", 5)
        if resource_id is not None and safe_id(resource_id) not in record["resources"]:
            raise ACPError("AI resource not pinned in session", 5)
        for rid, pinned in record["resources"].items():
            current = self.registry.inspect(rid)
            if (current["state"] not in USABLE or current["version"] != pinned["version"]
                    or current["sha256"] != pinned["sha256"]
                    or sorted(current["dependencies"]) != pinned["dependencies"]):
                raise ACPError("pinned AI resource revoked or changed", 5)
        if set(record["resources"]) != set(self._closure(record["roots"])):
            raise ACPError("pinned AI dependency closure changed", 5)
        return {"valid": True, "session_id": session_id,
                "resource_id": resource_id, "sha256": record["sha256"],
                "resources": sorted(record["resources"])}

    def check_use(self, session_id: str, resource_id: str, action: str = "READ") -> dict:
        self.validate(session_id, resource_id)
        record = self.registry.inspect(resource_id)
        if action not in {"READ", "EXECUTE"}: raise ACPError("invalid AI resource action", 5)
        relative = Path(record["path"]).resolve().relative_to(self.registry.repo).as_posix()
        authorization = authorize(self.s, session_id, action, self.registry.repo, relative)
        return {"allowed": True, "resource_id": resource_id, "action": action,
                "resource_sha256": record["sha256"], "authorization": authorization}
