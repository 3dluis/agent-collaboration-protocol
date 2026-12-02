"""Resolve legacy and distributed tasks without duplicating mutable records."""
from acp.development_cases.manager import Cases
from acp.storage import ACPError, Storage, safe_id


def owned(s: Storage, task_id: str, session: dict, *, for_write: bool = False) -> tuple[dict, bool]:
    identifier = safe_id(task_id)
    try: task = s.read(f"tasks/registry/{identifier}.json")
    except ACPError as exc:
        if exc.code != 3: raise
        task = s.read(f"tasks/{identifier}.json")
        if task.get("owner") != session["agent_id"]:
            raise ACPError("legacy task not owned by session", 5)
        return task, False
    if task.get("owner_session") != session["session_id"] or task.get("owner_principal") != session["principal"]:
        raise ACPError("distributed task not owned by session", 5)
    if task.get("project") != session.get("project"):
        raise ACPError("task project mismatch", 5)
    if task.get("case_id"):
        cases = Cases(s)
        case = cases.require_member(task["case_id"], role=session["role"])
        if session.get("active_case_id") != case["case_id"] or case["project"] != session["project"]:
            raise ACPError("task case context invalid", 5)
        if for_write and (case["state"] not in ("READY", "IN_PROGRESS", "UNDER_REVIEW",
                                                   "QA_IN_PROGRESS", "QA_CERTIFIED", "READY_FOR_INTEGRATION")
                          or not cases.approval_valid(case)):
            raise ACPError("case execution authority invalid", 5)
    if for_write and task["state"] != "IN_PROGRESS":
        raise ACPError("distributed task not in progress", 5)
    return task, True
