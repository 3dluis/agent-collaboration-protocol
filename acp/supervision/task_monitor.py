"""Supervision does not modify an executor's worktree or grant permissions."""
from acp.core import audit, event, identity
from acp.storage import ACPError, Storage, safe_id, utc

class TaskMonitor:
    def __init__(self, s: Storage): self.s = s

    def _supervisor(self, session_id: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in ("OFFLINE", "STALE", "TERMINATED"):
            raise ACPError("supervisor session inactive", 5)
        return session

    def assigned(self, session_id: str) -> list[dict]:
        session = self._supervisor(session_id)
        return [self._summary(t) for t in self.s.list("tasks/registry")
                if t["assigner_principal"] == session["principal"]]

    def status(self, task_id: str, session_id: str) -> dict:
        session = self._supervisor(session_id)
        task = self.s.read(f"tasks/registry/{safe_id(task_id)}.json")
        if session["principal"] not in (task["assigner_principal"], task["owner_principal"]):
            raise ACPError("task status denied", 5)
        return self._summary(task)

    def _summary(self, task: dict) -> dict:
        return {"task_id": task["task_id"], "title": task["title"], "state": task["state"],
                "assignee": task["owner_principal"] or task.get("recipient"),
                "owner_session": task["owner_session"], "dependencies": task["dependencies"],
                "progress_declared": task["progress_reports"],
                "results": task["results"], "risk": task["risk"],
                "recovery_state": task.get("recovery_state")}

    def request_correction(self, task_id: str, session_id: str, reason: str) -> dict:
        session = self._supervisor(session_id)
        if not reason.strip(): raise ACPError("correction reason required")
        def change(t):
            if t["assigner_principal"] != session["principal"]:
                raise ACPError("not task supervisor", 5)
            if t["state"] != "UNDER_REVIEW": raise ACPError("task is not under review", 3)
            t["state"] = "CORRECTION_REQUIRED"
            t.setdefault("corrections", []).append({"at": utc(), "reason": reason,
                                                     "session_id": session_id})
            t["updated_at"] = utc()
            return t
        result = self.s.mutate(f"tasks/registry/{safe_id(task_id)}.json", change)
        event(self.s, "TASK_CORRECTION_REQUESTED", task_id=task_id, session_id=session_id)
        audit(self.s, session["agent_id"], "supervision.request_correction", "ok", task_id=task_id)
        return self._summary(result)
