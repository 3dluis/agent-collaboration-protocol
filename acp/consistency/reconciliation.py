"""Persist selective context drift incidents without editing another worktree."""
from __future__ import annotations

import hashlib
from pathlib import Path

from acp.consistency.vector import ProjectStateVector
from acp.core import event
from acp.storage import ACPError, Storage, digest, utc


def reconcile(s: Storage) -> dict:
    created = 0
    checked = 0
    for workspace in s.list("workspaces"):
        vector_id = workspace.get("context_vector_id")
        if not vector_id or workspace.get("state") != "ACTIVE": continue
        checked += 1
        try:
            report = ProjectStateVector(s, Path(workspace["source_repo"])).compare(vector_id)
            if report["status"] == "CURRENT": continue
            status, affected, fingerprint = "INVALIDATED", report["affected"], report["current_sha256"]
        except (ACPError, OSError) as exc:
            status, affected, fingerprint = "UNVERIFIABLE", [], digest({"error": str(exc)})
        incident_id = hashlib.sha256((workspace["workspace_id"] + vector_id
                                      + status + fingerprint).encode()).hexdigest()
        incident = {"incident_id": incident_id, "workspace_id": workspace["workspace_id"],
                    "session_id": workspace["session_id"], "task_id": workspace["task_id"],
                    "vector_id": vector_id, "status": status, "affected": affected,
                    "observed_at": utc()}
        try: s.publish(f"consistency/incidents/{incident_id}.json", incident)
        except ACPError as exc:
            if exc.code != 3: raise
            continue
        created += 1
        session = s.read(f"sessions/{workspace['session_id']}.json")
        principal = session["principal"]
        recipient = hashlib.sha256(principal.encode()).hexdigest()
        note = {"notification_id": incident_id, "recipient_principal": principal,
                "type": "CONTEXT_INVALIDATED", "incident_id": incident_id,
                "workspace_id": workspace["workspace_id"], "task_id": workspace["task_id"],
                "status": status, "at": utc()}
        try: s.publish(f"notifications/{recipient}/{incident_id}.json", note)
        except ACPError as exc:
            if exc.code != 3: raise
        event(s, "PROJECT_CONTEXT_INVALIDATED", incident_id=incident_id,
              workspace_id=workspace["workspace_id"], task_id=workspace["task_id"])
    return {"checked": checked, "created": created}
