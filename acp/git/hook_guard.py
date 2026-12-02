"""Git hook checks; cooperative because --no-verify can bypass local hooks."""
from pathlib import Path
import subprocess

from acp.changesets.manifest import Manifests
from acp.git.branch_manager import git, protected
from acp.locking.hierarchy import overlaps
from acp.locking.lease_manager import LeaseManager
from acp.storage import ACPError, Storage
from acp.workspace.manager import WorkspaceManager

def check(s: Storage, session_id: str, phase: str, cwd: Path | None = None) -> dict:
    path = Path(cwd or Path.cwd()).resolve()
    branch = git(path, "branch", "--show-current")
    if protected(branch): raise ACPError("protected branch cannot be modified directly", 5)
    workspace = WorkspaceManager(s).current(path)
    WorkspaceManager(s).validate(workspace["workspace_id"], session_id, for_write=True)
    if phase == "pre-push":
        return {"allowed": True, "branch": branch, "scope": "local hook only; server policy required"}
    if phase != "pre-commit": raise ACPError("invalid hook phase")
    output = subprocess.run(["git", "diff", "--cached", "--name-only", "-z"], cwd=path,
                            capture_output=True, check=True).stdout
    staged = [x.decode() for x in output.split(b"\0") if x]
    manifests = [x for x in Manifests(s).list() if x["session_id"] == session_id and
                 x["workspace_id"] == workspace["workspace_id"] and x["state"] == "PROPOSED"]
    if staged and not manifests: raise ACPError("no change intent for staged files", 5)
    declared = {r for m in manifests for r in m["resources"]}
    for file in staged:
        resource = "file:" + file.casefold()
        if not any(overlaps(resource, item) for item in declared):
            raise ACPError(f"staged file outside change intent: {file}", 5)
        lock = LeaseManager(s).status(resource)
        holder = lock.get("holders", {}).get(session_id)
        if not holder: raise ACPError(f"no lease for staged file: {file}", 5)
        LeaseManager(s).validate(resource, session_id, holder["fence"])
    return {"allowed": True, "branch": branch, "staged": staged}
