"""Mediated Git read/fetch operations; destructive verbs are absent by design."""
from pathlib import Path
import os
import subprocess

from acp.git.guardian import inspect
from acp.storage import ACPError, Storage
from acp.workspace.manager import WorkspaceManager

def _environment() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

def _run(repo: Path, args: list[str]) -> str:
    p = subprocess.run(["git", "--no-pager", *args], cwd=repo, capture_output=True, text=True,
                       env=_environment(), timeout=120)
    if p.returncode: raise ACPError(p.stderr.strip() or "Git gateway command failed", 3)
    return p.stdout.strip()

class GitGateway:
    def __init__(self, s: Storage): self.s = s

    def _workspace(self, workspace_id: str, session_id: str) -> dict:
        workspace = WorkspaceManager(self.s).validate(workspace_id, session_id)
        if not inspect(self.s, workspace_id)["valid"]:
            raise ACPError("branch guardian validation failed", 5)
        return workspace

    def diff(self, workspace_id: str, session_id: str) -> dict:
        workspace = self._workspace(workspace_id, session_id)
        path = Path(workspace["path"])
        return {"branch": workspace["branch"], "stat": _run(path, ["diff", "--stat"]),
                "staged_stat": _run(path, ["diff", "--cached", "--stat"])}

    def fetch(self, workspace_id: str, session_id: str, remote: str) -> dict:
        workspace = self._workspace(workspace_id, session_id)
        path = Path(workspace["path"])
        if remote not in _run(path, ["remote"]).splitlines():
            raise ACPError("unknown Git remote", 5)
        target = workspace["target_branch"]
        _run(path, ["fetch", "--no-tags", "--", remote, "refs/heads/" + target])
        fetched = _run(path, ["rev-parse", "FETCH_HEAD"])
        return {"remote": remote, "target_branch": target, "fetched_oid": fetched,
                "local_branch": workspace["branch"], "worktree_changed": False}

    def sync_plan(self, workspace_id: str, session_id: str, remote: str) -> dict:
        workspace = self._workspace(workspace_id, session_id)
        from acp.checkpoints.manager import Checkpoints
        checkpoint = Checkpoints(self.s).create(workspace_id, session_id, reason="before git sync")
        fetch = self.fetch(workspace_id, session_id, remote)
        path = Path(workspace["path"])
        source = _run(path, ["rev-parse", "HEAD"])
        target = fetch["fetched_oid"]
        from acp.git.merge_simulator import simulate
        simulation = simulate(path, target, source)
        return {"state": "PREFLIGHT_ONLY", "checkpoint_id": checkpoint["checkpoint_id"],
                "source_oid": source, "target_oid": target, "merge": simulation,
                "branch": workspace["branch"], "next_step": "review and integrate through merge queue"}
