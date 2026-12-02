"""Checkpoint-backed task suspension and non-destructive resumption."""
import uuid
from pathlib import Path

from acp.checkpoints.manager import Checkpoints
from acp.core import audit, own_agent, event
from acp.git.branch_manager import git
from acp.locking.lease_manager import LeaseManager
from acp.storage import ACPError, Storage, safe_id, utc
from acp.workspace.manager import WorkspaceManager

class Preemptions:
    def __init__(self, s: Storage): self.s = s

    def suspend(self, task_id: str, actor: str, workspace_id: str,
                release_resources: list[str] | None = None) -> dict:
        agent = own_agent(self.s, actor)
        task = self.s.read(f"tasks/{safe_id(task_id)}.json")
        if task["owner"] != actor or task["state"] not in ("ASSIGNED", "IN_PROGRESS", "REVIEW"):
            raise ACPError("task cannot be preempted", 5)
        workspace = WorkspaceManager(self.s).validate(workspace_id, agent["session_id"])
        if workspace["task_id"] != task_id: raise ACPError("workspace/task mismatch", 5)
        checkpoint = Checkpoints(self.s).create(workspace_id, agent["session_id"], reason="task preemption")
        if not Checkpoints(self.s).verify(checkpoint["checkpoint_id"])["valid"]:
            raise ACPError("preemption checkpoint invalid", 5)
        released = []
        for resource in release_resources or []:
            lock = LeaseManager(self.s).status(resource)
            holder = lock.get("holders", {}).get(agent["session_id"])
            if not holder or holder.get("task_id") != task_id:
                raise ACPError("requested lease does not belong to task", 5)
            LeaseManager(self.s).release(resource, actor, holder["fence"])
            released.append(resource)
        pid = str(uuid.uuid4())
        record = {"preemption_id": pid, "task_id": task_id, "actor": actor,
                  "session_id": agent["session_id"], "workspace_id": workspace_id,
                  "checkpoint_id": checkpoint["checkpoint_id"], "previous_state": task["state"],
                  "head": checkpoint["head"], "branch": workspace["branch"],
                  "released_resources": released, "state": "SUSPENDED", "created_at": utc(), "revision": 0}
        with self.s.guard("preempt-" + safe_id(task_id)[:24]):
            def suspend_task(current):
                if current["owner"] != actor or current["state"] != task["state"]:
                    raise ACPError("task changed during preemption", 3)
                current["state"] = "SUSPENDED"; current["preemption_id"] = pid
                current["updated_at"] = utc()
                return current
            self.s.publish(f"changes/preemptions/{pid}.json", record)
            self.s.mutate(f"tasks/{task_id}.json", suspend_task)
        event(self.s, "TASK_PREEMPTED", task_id=task_id, preemption_id=pid)
        audit(self.s, actor, "change.preempt", "ok", task_id=task_id, checkpoint_id=checkpoint["checkpoint_id"])
        return record

    def resume(self, preemption_id: str, actor: str) -> dict:
        agent = own_agent(self.s, actor)
        record = self.s.read(f"changes/preemptions/{safe_id(preemption_id)}.json")
        if record["actor"] != actor or record["session_id"] != agent["session_id"]:
            raise ACPError("preemption belongs to another session", 5)
        if record["state"] != "SUSPENDED": raise ACPError("preemption already processed", 3)
        if not Checkpoints(self.s).verify(record["checkpoint_id"])["valid"]:
            raise ACPError("checkpoint corrupted", 5)
        workspace = WorkspaceManager(self.s).validate(record["workspace_id"], agent["session_id"])
        if git(Path(workspace["path"]), "rev-parse", "HEAD") != record["head"]:
            raise ACPError("worktree HEAD changed during suspension", 3)
        with self.s.guard("preempt-" + safe_id(record["task_id"])[:24]):
            def resume_task(task):
                if task["state"] != "SUSPENDED" or task.get("preemption_id") != preemption_id:
                    raise ACPError("task suspension changed", 3)
                for dep in task["dependencies"]:
                    if self.s.read(f"tasks/{dep}.json")["state"] != "COMPLETED":
                        raise ACPError("task dependency changed", 3)
                task["state"] = record["previous_state"]; task["updated_at"] = utc()
                task["leases_to_reacquire"] = record["released_resources"]
                return task
            task = self.s.mutate(f"tasks/{record['task_id']}.json", resume_task)
            self.s.mutate(f"changes/preemptions/{preemption_id}.json",
                          lambda x: {**x, "state": "RESUMED", "resumed_at": utc()})
        audit(self.s, actor, "change.resume", "ok", task_id=record["task_id"])
        return {"task": task, "leases_to_reacquire": record["released_resources"]}
