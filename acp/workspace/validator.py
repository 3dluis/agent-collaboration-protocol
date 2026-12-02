from pathlib import Path
from acp.storage import ACPError
from .manager import WorkspaceManager, git

def require_clean_head(manager: WorkspaceManager, workspace_id: str, session_id: str) -> dict:
    record = manager.validate(workspace_id, session_id)
    path = Path(record["path"])
    if git(path, "status", "--porcelain"):
        raise ACPError("uncommitted staged, unstaged or untracked changes", 3)
    return record
