"""Branch pinning and non-destructive incident recording."""
import json
from pathlib import Path
import subprocess
import uuid

from acp.core import audit, event
from acp.git.branch_manager import git
from acp.storage import ACPError, Storage, digest, safe_id, utc

def policy(repo: Path) -> dict:
    path = repo / "config/acp/branch-guardian.json"
    if path.exists():
        data = json.loads(path.read_text())
    else:
        branch = git(repo, "branch", "--show-current")
        if not branch: raise ACPError("cannot infer target branch from detached HEAD", 5)
        data = {"version": 1, "mode": "PINNED_WORKTREE", "target_branch": branch,
                "deny_destructive_gateway": True, "checkpoint_before_sync": True}
    if data.get("mode") not in ("PINNED_WORKTREE", "ISOLATED_CLONE", "SINGLE_BRANCH_MANAGED", "SHARED_BRANCH"):
        raise ACPError("invalid branch guardian mode", 5)
    if not data.get("target_branch") or not data.get("deny_destructive_gateway", False):
        raise ACPError("unsafe branch guardian policy", 5)
    data["_sha256"] = digest(data)
    return data

def inspect(s: Storage, workspace_id: str) -> dict:
    workspace = s.read(f"workspaces/{safe_id(workspace_id)}.json")
    path = Path(workspace["path"])
    if not path.is_dir(): raise ACPError("worktree missing", 3)
    def probe(*args):
        p = subprocess.run(["git", *args], cwd=path, capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None
    branch = probe("symbolic-ref", "--quiet", "--short", "HEAD")
    head = probe("rev-parse", "HEAD")
    common = probe("rev-parse", "--path-format=absolute", "--git-common-dir")
    current_policy = policy(Path(workspace.get("source_repo", workspace["repo"])))
    checks = {"active": workspace["state"] == "ACTIVE", "branch": branch == workspace["branch"],
              "head_attached": branch is not None, "git_common_dir": common == workspace["git_common_dir"],
              "policy": current_policy["_sha256"] == workspace.get("branch_policy_hash"),
              "target_branch": current_policy["target_branch"] == workspace.get("target_branch")}
    return {"workspace_id": workspace_id, "valid": all(checks.values()), "checks": checks,
            "observed": {"branch": branch, "head": head, "git_common_dir": common},
            "expected": {"branch": workspace["branch"], "target_branch": workspace.get("target_branch")}}

def monitor(s: Storage, workspace_id: str) -> dict:
    report = inspect(s, workspace_id)
    if report["valid"]: return report
    workspace = s.read(f"workspaces/{safe_id(workspace_id)}.json")
    with s.guard("git-incident-" + safe_id(workspace_id)[:24]):
        existing = [x for x in s.list("git/incidents") if x.get("workspace_id") == workspace_id and x["state"] == "OPEN"]
        if existing: return {**report, "incident_id": existing[0]["incident_id"]}
        incident_id = str(uuid.uuid4())
        record = {"incident_id": incident_id, "workspace_id": workspace_id, "session_id": workspace["session_id"],
                  "agent_id": workspace["agent_id"], "state": "OPEN", "report": report,
                  "created_at": utc(), "revision": 0}
        s.publish(f"git/incidents/{incident_id}.json", record)
        s.mutate(f"workspaces/{workspace_id}.json", lambda x: {**x, "state": "QUARANTINED",
                                                             "incident_id": incident_id})
    event(s, "GIT_BRANCH_DRIFT", incident_id=incident_id, workspace_id=workspace_id)
    audit(s, workspace["agent_id"], "git.guardian.monitor", "quarantined", incident_id=incident_id)
    return {**report, "incident_id": incident_id}
