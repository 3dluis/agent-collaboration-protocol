"""Read-only, fail-closed report for ACP protected operation gates."""
from __future__ import annotations

from acp.core import identity
from acp.storage import ACPError, Storage, safe_id, utc

OPERATIONS = {"QG-PREFLIGHT", "QG-CHANGE", "QG-COMMIT", "QG-CASE",
              "QG-PUBLISH", "QG-INTEGRATION", "QG-RELEASE", "QG-RUNTIME"}


def run(s: Storage, session_id: str, operation: str, *, workspace_id: str | None = None,
        task_id: str | None = None, changeset_id: str | None = None,
        queue_id: str | None = None, fences: dict[str, int] | None = None) -> dict:
    if operation not in OPERATIONS: raise ACPError("unknown preflight operation")
    checks = []
    def add(name: str, result: str, reason: str):
        checks.append({"control": name, "result": result, "reason": reason})
    try:
        doctor = s.doctor()
        add("storage", "PASS" if doctor["safe_writes"] else "FAIL",
            "storage doctor " + ("passed" if doctor["safe_writes"] else "failed"))
    except (ACPError, OSError):
        add("storage", "FAIL", "storage unavailable")
    if operation != "QG-PREFLIGHT":
        from acp.consistency.health import inspect as control_health
        health = control_health(s)
        add("control_plane", "PASS" if health["state"] == "HEALTHY" else "FAIL",
            health["state"] + ": " + ", ".join(health["reasons"]))
        try:
            pinned = s.read(f"consistency/ai-pins/{safe_id(session_id)}.json")
        except ACPError as exc:
            if exc.code != 3: add("ai_resource_pins", "FAIL", str(exc))
        else:
            try:
                from pathlib import Path
                from acp.ai.pinning import ResourcePins
                ResourcePins(s, Path(pinned["repo"])).validate(session_id)
                add("ai_resource_pins", "PASS", "pinned versions and revocations current")
            except (ACPError, KeyError, OSError, ValueError) as exc:
                add("ai_resource_pins", "FAIL", str(exc))
    session = None
    try:
        session = s.read(f"sessions/{safe_id(session_id)}.json")
        valid = session["principal"] == identity() and session["status"] not in (
            "STALE", "OFFLINE", "TERMINATED", "QUARANTINED", "DISCONNECTED")
        add("session", "PASS" if valid else "FAIL", "OS identity and session state")
    except (ACPError, KeyError):
        add("session", "FAIL", "session missing or invalid")
    workspace = None
    if workspace_id:
        try:
            from acp.workspace.manager import WorkspaceManager
            workspace = WorkspaceManager(s).validate(
                workspace_id, session_id, for_write=operation in {"QG-CHANGE", "QG-COMMIT"})
            add("workspace", "PASS", "branch, owner and context vector valid")
        except (ACPError, KeyError, OSError) as exc:
            add("workspace", "FAIL", str(exc))
    elif operation != "QG-PREFLIGHT":
        add("workspace", "FAIL", "workspace required")
    if task_id:
        try:
            from acp.tasks.lookup import owned
            task, _ = owned(s, task_id, session, for_write=operation in {"QG-CHANGE", "QG-COMMIT"})
            if workspace and workspace["task_id"] != task_id:
                raise ACPError("task and workspace differ", 5)
            add("task", "PASS", "task ownership and state valid")
        except (ACPError, KeyError, TypeError) as exc:
            add("task", "FAIL", str(exc))
    elif operation in {"QG-CHANGE", "QG-COMMIT", "QG-CASE", "QG-PUBLISH", "QG-INTEGRATION"}:
        add("task", "FAIL", "task required")
    if operation == "QG-CHANGE":
        try:
            from acp.changesets.manifest import resources
            from acp.locking.lease_manager import LeaseManager
            change = s.read(f"changesets/{safe_id(changeset_id)}.json")
            if (change["session_id"] != session_id or change["task_id"] != task_id
                    or change["workspace_id"] != workspace_id
                    or resources(change["impact"]) != change["resources"]):
                raise ACPError("change intent does not match operation", 5)
            add("change_intent", "PASS", "declared resources match")
            valid_fences = fences or {}
            for resource in change["resources"]:
                LeaseManager(s).validate(resource, session_id, valid_fences[resource])
            add("leases", "PASS", "all declared resources fenced")
            if workspace:
                from pathlib import Path
                from acp.consistency.ownership import Ownership
                owners = Ownership(s, Path(workspace["source_repo"]))
                for resource in change["resources"]:
                    owners.check(session_id, resource)
                add("resource_ownership", "PASS", "active ownership declarations checked")
        except (ACPError, KeyError, TypeError) as exc:
            add("change_intent_or_leases", "FAIL", str(exc))
    elif operation == "QG-INTEGRATION":
        try:
            from acp.integration.merge_queue import MergeQueue
            entry = s.read(f"merge-queues/{safe_id(queue_id)}.json")
            if entry["session_id"] != session_id or entry["changeset_id"] != changeset_id:
                raise ACPError("queue candidate differs from preflight", 5)
            report = MergeQueue(s).validate(queue_id)
            add("integration", "PASS" if report["passed"] else "FAIL",
                "merge queue quality gate")
        except (ACPError, KeyError, TypeError) as exc:
            add("integration", "FAIL", str(exc))
    elif operation in {"QG-COMMIT", "QG-CASE", "QG-PUBLISH", "QG-RELEASE", "QG-RUNTIME"}:
        add("operation_gate", "UNVERIFIABLE", "consolidated gate not yet implemented for this operation")
    passed = all(item["result"] in ("PASS", "NOT_APPLICABLE") for item in checks)
    return {"operation": operation, "session_id": session_id, "passed": passed,
            "checks": checks, "failed": [x for x in checks if x["result"] == "FAIL"],
            "unverifiable": [x for x in checks if x["result"] == "UNVERIFIABLE"],
            "at": utc()}
