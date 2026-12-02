from pathlib import Path
import base64
import os
import subprocess
import tempfile

from acp.storage import ACPError, Storage, safe_id
from acp.workspace.manager import WorkspaceManager, git
from acp.core import audit
from .manager import Checkpoints

def dry_run(s: Storage, checkpoint_id: str, session_id: str) -> dict:
    record = s.read(f"checkpoints/{safe_id(checkpoint_id)}.json")
    if record["session_id"] != session_id: raise ACPError("checkpoint belongs to another session", 5)
    workspace = WorkspaceManager(s).validate(record["workspace_id"], session_id)
    valid = Checkpoints(s).verify(checkpoint_id)["valid"]
    head = git(Path(workspace["path"]), "rev-parse", "HEAD")
    clean = not bool(git(Path(workspace["path"]), "status", "--porcelain"))
    return {"checkpoint_id": checkpoint_id, "integrity": valid, "head_matches": head == record["head"],
            "worktree_clean": clean, "safe_to_restore": valid and head == record["head"] and clean}

def restore(s: Storage, checkpoint_id: str, session_id: str) -> dict:
    report = dry_run(s, checkpoint_id, session_id)
    if not report["safe_to_restore"]: raise ACPError("checkpoint restore preflight failed", 3)
    record = s.read(f"checkpoints/{safe_id(checkpoint_id)}.json")
    workspace = WorkspaceManager(s).validate(record["workspace_id"], session_id)
    path = Path(workspace["path"])
    payload = record["payload"]
    staged = base64.b64decode(payload["staged"])
    unstaged = base64.b64decode(payload["unstaged"])
    if staged:
        p = subprocess.run(["git", "apply", "--index"], input=staged, cwd=path, capture_output=True)
        if p.returncode: raise ACPError("staged patch restore failed: " + p.stderr.decode(errors="replace"), 3)
    if unstaged:
        p = subprocess.run(["git", "apply"], input=unstaged, cwd=path, capture_output=True)
        if p.returncode: raise ACPError("unstaged patch restore failed: " + p.stderr.decode(errors="replace"), 3)
    for name, data in payload["untracked"].items():
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts: raise ACPError("unsafe untracked path")
        target = path / rel
        cursor = path
        for part in rel.parts[:-1]:
            cursor = cursor / part
            if cursor.is_symlink(): raise ACPError("symlink in checkpoint target")
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(base64.b64decode(data)); f.flush(); os.fsync(f.fileno())
    audit(s, workspace["agent_id"], "accc.checkpoint.restore", "ok", checkpoint_id=checkpoint_id)
    return {"checkpoint_id": checkpoint_id, "restored": True}
