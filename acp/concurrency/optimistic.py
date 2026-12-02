"""Cooperative compare-and-swap for files in an isolated worktree."""
import hashlib
import os
from pathlib import Path
import tempfile

from acp.changesets.manifest import Manifests
from acp.core import audit, event, own_agent
from acp.locking.hierarchy import overlaps
from acp.locking.lease_manager import LeaseManager
from acp.locking.resource_resolver import canonical
from acp.storage import ACPError, Storage
from acp.workspace.manager import WorkspaceManager

def file_hash(path: Path) -> str | None:
    if not path.exists(): return None
    if path.is_symlink() or not path.is_file(): raise ACPError("unsafe file type")
    return hashlib.sha256(path.read_bytes()).hexdigest()

def safe_write(s: Storage, workspace_id: str, changeset_id: str, relative: str,
               expected_sha256: str | None, content: bytes, agent_id: str, fence: int) -> dict:
    if not isinstance(content, bytes) or len(content) > 16 * 1024 * 1024:
        raise ACPError("content must be bytes below 16 MiB")
    agent = own_agent(s, agent_id)
    workspace = WorkspaceManager(s).validate(workspace_id, agent["session_id"], for_write=True)
    from acp.roles.access import authorize
    authorize(s, agent["session_id"], "WRITE", Path(workspace["path"]), relative)
    manifest = s.read(f"changesets/{changeset_id}.json")
    if manifest["session_id"] != agent["session_id"] or manifest["workspace_id"] != workspace_id:
        raise ACPError("changeset ownership mismatch", 5)
    resource = canonical("file:" + relative, Path(workspace["path"]))
    if not any(declared == resource or (declared.startswith("dir:") and overlaps(declared, resource))
               for declared in manifest["resources"]):
        raise ACPError("file outside declared impact", 5)
    parts = Path(relative).parts
    if Path(relative).is_absolute() or any(p in (".", "..") for p in parts):
        raise ACPError("invalid file path")
    target = Path(workspace["path"]).joinpath(*parts)
    if target.is_symlink() or any(parent.is_symlink() for parent in target.parents if parent != target.anchor):
        raise ACPError("symlinked file path")
    with s.guard("accc-lock-table"):
        LeaseManager(s).validate(resource, agent["session_id"], fence)
        current = file_hash(target)
        if current != expected_sha256:
            raise ACPError("optimistic conflict: file changed since read", 3)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".accc-", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(content); f.flush(); os.fsync(f.fileno())
            os.replace(name, target)
            if os.name != "nt":
                dirfd = os.open(target.parent, os.O_RDONLY)
                try: os.fsync(dirfd)
                finally: os.close(dirfd)
        finally:
            Path(name).unlink(missing_ok=True)
    after = hashlib.sha256(content).hexdigest()
    audit(s, agent_id, "accc.file.cas", "ok", resource=resource, before=current, after=after,
          changeset_id=changeset_id, fence=fence)
    event(s, "FILE_CHANGED", resource=resource, changeset_id=changeset_id, sha256=after)
    return {"resource": resource, "sha256": after, "previous_sha256": current, "fence": fence}
