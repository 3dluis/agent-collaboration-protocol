"""Compact, verifiable collaboration context without private conversation history."""
from pathlib import Path
from acp.core import Registry, identity
from acp.identity.authorization import require_owner
from acp.storage import ACPError, Storage, digest, safe_id

def snapshot(s: Storage, session_id: str) -> dict:
    session = s.read(f"sessions/{safe_id(session_id)}.json")
    require_owner(session)
    agent = s.read(f"agents/registry/{session['agent_id']}.json")
    tasks = [t for t in s.list("tasks") if t.get("owner") == agent["agent_id"]]
    workspaces = [w for w in s.list("workspaces") if w.get("session_id") == session_id]
    messages = []
    from acp.core import Messenger
    if agent["status"] not in ("OFFLINE", "STALE"):
        messages = [{"message_id": m["message_id"], "type": m["message_type"],
                     "priority": m["priority"], "thread_id": m["thread_id"]}
                    for m in Messenger(s).inbox(agent["agent_id"])]
        from acp.messaging.service import ReliableMessages
        messages += [{"message_id": m["message_id"], "type": m["message_type"],
                      "priority": m["priority"], "conversation_id": m["conversation_id"]}
                     for m in ReliableMessages(s).inbox(agent["agent_id"])]
    decisions = [d for d in s.list("decisions/requests")
                 if d.get("requester_session") == session_id or identity() in d.get("recipients", [])]
    approvals = [a for a in s.list("approvals/requests")
                 if a.get("author_principal") == identity()
                 or identity() in a.get("policy", {}).get("approvers", [])]
    locks = [{"resource": lock["resource"], "holder": lock["holders"][session_id]}
             for lock in s.list("locks") if session_id in lock.get("holders", {})]
    result = {"session_id": session_id, "agent_id": agent["agent_id"],
              "runtime_id": session["runtime"]["instance_id"], "role": session["role"],
              "status": session["status"], "project": session["project"],
              "tasks": [{"task_id": t["task_id"], "state": t["state"],
                         "dependencies": t["dependencies"]} for t in tasks],
              "workspaces": [{"workspace_id": w["workspace_id"], "branch": w["branch"],
                              "path": w["path"], "state": w["state"]} for w in workspaces],
              "pending_messages": messages, "decision_ids": [d["decision_id"] for d in decisions],
              "approval_ids": [a["request_id"] for a in approvals],
              "locks": locks, "active_agents": [a["agent_id"] for a in Registry(s).list()
                                                if a["status"] not in ("OFFLINE", "STALE")],
              "context_index": s.list("context/index")[-20:]}
    from acp.tasks.assignment import TaskAssignments
    from acp.instructions.manager import Instructions
    from acp.development_cases.manager import Cases
    result["distributed_tasks_pending"] = [t["task_id"] for t in TaskAssignments(s).inbox(session_id)]
    result["effective_instructions"] = Instructions(s).effective(session_id)
    result["active_case_id"] = session.get("active_case_id")
    result["authorized_case_ids"] = Cases(s).for_session(session)
    try:
        pinned = s.read(f"consistency/ai-pins/{safe_id(session_id)}.json")
    except ACPError as exc:
        result["ai_pins"] = {"state": "NOT_CONFIGURED" if exc.code == 3 else "INVALIDATED",
                             "resources": []}
    else:
        from acp.ai.pinning import ResourcePins
        try:
            ResourcePins(s, Path(pinned["repo"])).validate(session_id)
            state = "CURRENT"
        except (ACPError, KeyError, OSError, ValueError):
            state = "INVALIDATED"
        result["ai_pins"] = {"state": state, "resources": sorted(pinned.get("resources", {}))}
    result["sha256"] = digest(result)
    return result
