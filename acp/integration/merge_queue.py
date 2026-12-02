"""Serialized local fast-forward queue with Git update-ref compare-and-swap."""
from pathlib import Path
import hashlib
import subprocess
import uuid

from acp.core import audit, own_agent, event
from acp.git.branch_manager import git, ref_oid
from acp.storage import ACPError, Storage, safe_id, utc
from acp.workspace.manager import WorkspaceManager
from .quality_gate import execute as quality_gate

class MergeQueue:
    def __init__(self, s: Storage): self.s = s

    def enqueue(self, changeset_id: str, actor: str, target_branch: str, *,
                review_id: str | None = None, tests: list[str] | None = None,
                fences: dict[str, int] | None = None, authorization_id: str | None = None,
                priority: int = 5, change_id: str | None = None) -> dict:
        agent = own_agent(self.s, actor)
        changeset = self.s.read(f"changesets/{safe_id(changeset_id)}.json")
        if changeset["session_id"] != agent["session_id"]: raise ACPError("changeset not owned", 5)
        workspace = WorkspaceManager(self.s).validate(changeset["workspace_id"], agent["session_id"])
        if change_id:
            from acp.emergency.quality import validate as change_gate
            change = self.s.read(f"changes/records/{safe_id(change_id)}.json")
            if (change["state"] != "READY_TO_MERGE" or change["task_id"] != changeset["task_id"]
                    or change.get("workspace_id") != changeset["workspace_id"]):
                raise ACPError("change is not approved for this changeset", 5)
            change_gate(self.s, change)
            priority = change["classification"]["priority"]
        repo = Path(workspace["repo"])
        source = git(Path(workspace["path"]), "rev-parse", "HEAD")
        target = ref_oid(repo, target_branch)
        qid = str(uuid.uuid4())
        entry = {"queue_id": qid, "changeset_id": changeset_id, "session_id": agent["session_id"],
                 "case_id": changeset.get("case_id"),
                 "source_branch": workspace["branch"], "target_branch": target_branch,
                 "source_oid": source, "target_oid": target, "base_oid": workspace["base_commit"],
                 "review_id": review_id, "tests": tests or [], "fences": fences or {},
                 "authorization_id": authorization_id, "actor_agent": actor, "priority": priority,
                 "change_id": change_id,
                 "state": "QUEUED", "created_at": utc(), "revision": 0}
        self.s.publish(f"merge-queues/{qid}.json", entry)
        audit(self.s, actor, "accc.merge.enqueue", "ok", queue_id=qid)
        event(self.s, "MERGE_REQUESTED", queue_id=qid)
        return entry

    def status(self, target_branch: str | None = None) -> list[dict]:
        entries = self.s.list("merge-queues")
        if target_branch: entries = [x for x in entries if x["target_branch"] == target_branch]
        return sorted(entries, key=lambda x: (-x["priority"], x["created_at"]))

    def validate(self, queue_id: str) -> dict:
        entry = self.s.read(f"merge-queues/{safe_id(queue_id)}.json")
        return quality_gate(self.s, entry)

    def submit_pr(self, queue_id: str, actor: str, client) -> dict:
        """Submit an exact candidate for external review; never auto-complete it."""
        entry = self.s.read(f"merge-queues/{safe_id(queue_id)}.json")
        agent = own_agent(self.s, actor)
        if entry["session_id"] != agent["session_id"]: raise ACPError("queue item not owned", 5)
        key = "merge-" + hashlib.sha256(entry["target_branch"].encode()).hexdigest()[:24]
        with self.s.guard(key):
            current = self.s.read(f"merge-queues/{safe_id(queue_id)}.json")
            if current["state"] == "PR_OPEN": return current
            if current["state"] != "QUEUED": raise ACPError("queue item unavailable", 3)
            first = next((x for x in self.status(entry["target_branch"]) if x["state"] == "QUEUED"), None)
            if not first or first["queue_id"] != queue_id: raise ACPError("another item is ahead in queue", 3)
            report = quality_gate(self.s, current)
            if not report["passed"]: raise ACPError("integration quality gate blocked candidate", 3)
            if (client.ref_oid(current["source_branch"]) != current["source_oid"].lower()
                    or client.ref_oid(current["target_branch"]) != current["target_oid"].lower()):
                raise ACPError("remote candidate differs from validated candidate", 3)
            marker = "ACP-Queue-ID: " + queue_id
            pr = client.find_active_pr(current["source_branch"], current["target_branch"], marker)
            if pr is None:
                pr = client.create_pr(current["source_branch"], current["target_branch"],
                                      "ACP changeset " + current["changeset_id"],
                                      marker + "\nSource: " + current["source_oid"]
                                      + "\nTarget: " + current["target_oid"])
            # A moving remote ref cannot invalidate evidence silently. The PR remains
            # open for review, but the ACP record shows that fresh checks are needed.
            remote_unchanged = (client.ref_oid(current["source_branch"]) == current["source_oid"].lower()
                                and client.ref_oid(current["target_branch"]) == current["target_oid"].lower())
            result = self.s.mutate(f"merge-queues/{queue_id}.json",
                                   lambda x: {**x, "state": "PR_OPEN", "provider": "AZURE_DEVOPS",
                                              "provider_pr_id": pr["pullRequestId"],
                                              "remote_candidate_unchanged": remote_unchanged,
                                              "submitted_at": utc(), "report": report})
        audit(self.s, actor, "accc.merge.submit_pr", "ok", queue_id=queue_id)
        event(self.s, "MERGE_PR_SUBMITTED", queue_id=queue_id)
        return result

    def execute(self, queue_id: str, actor: str) -> dict:
        entry = self.s.read(f"merge-queues/{safe_id(queue_id)}.json")
        agent = own_agent(self.s, actor)
        if entry["session_id"] != agent["session_id"]: raise ACPError("queue item not owned by session", 5)
        key = "merge-" + hashlib.sha256(entry["target_branch"].encode()).hexdigest()[:24]
        with self.s.guard(key):
            current = self.s.read(f"merge-queues/{safe_id(queue_id)}.json")
            if current["state"] != "QUEUED": raise ACPError("queue item unavailable", 3)
            first = next((x for x in self.status(entry["target_branch"]) if x["state"] == "QUEUED"), None)
            if not first or first["queue_id"] != queue_id: raise ACPError("another item is ahead in queue", 3)
            report = quality_gate(self.s, current)
            if not report["passed"]:
                self.s.mutate(f"merge-queues/{queue_id}.json", lambda x: {**x, "state": "BLOCKED", "report": report})
                event(self.s, "MERGE_BLOCKED", queue_id=queue_id)
                raise ACPError("integration quality gate blocked candidate", 3)
            changeset = self.s.read(f"changesets/{entry['changeset_id']}.json")
            workspace = self.s.read(f"workspaces/{changeset['workspace_id']}.json")
            repo = Path(workspace["repo"])
            worktrees = git(repo, "worktree", "list", "--porcelain")
            if any(line == "branch refs/heads/" + entry["target_branch"] for line in worktrees.splitlines()):
                raise ACPError("target branch checked out; use provider PR", 5)
            p = subprocess.run(["git", "update-ref", "refs/heads/" + entry["target_branch"],
                                entry["source_oid"], entry["target_oid"]], cwd=repo, capture_output=True, text=True)
            if p.returncode: raise ACPError("target ref changed during integration: " + p.stderr.strip(), 3)
            result = self.s.mutate(f"merge-queues/{queue_id}.json",
                                   lambda x: {**x, "state": "INTEGRATED", "integrated_at": utc(), "report": report})
        audit(self.s, actor, "accc.merge.execute", "ok", queue_id=queue_id)
        event(self.s, "MERGE_COMPLETED", queue_id=queue_id)
        return result
