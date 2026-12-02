import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import uuid

from acp.core import audit
from acp.storage import ACPError, Storage, safe_id, utc
from acp.workspace.manager import WorkspaceManager, git

SECRET = re.compile(rb"(?i)(-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|(?:api[_-]?key|password|secret)\s*[:=]\s*[^\s]{6,})")

class Checkpoints:
    def __init__(self, s: Storage): self.s = s

    def create(self, workspace_id: str, session_id: str, *, reason: str) -> dict:
        if not reason: raise ACPError("checkpoint reason required")
        if self.s.root.stat().st_mode & 0o070:
            raise ACPError("content checkpoints require private ACP_HOME", 5)
        workspace = WorkspaceManager(self.s).validate(workspace_id, session_id)
        path = Path(workspace["path"])
        def raw(*args):
            p = subprocess.run(["git", *args], cwd=path, capture_output=True)
            if p.returncode: raise ACPError(p.stderr.decode(errors="replace"), 3)
            return p.stdout
        staged = raw("diff", "--cached", "--binary")
        unstaged = raw("diff", "--binary")
        names = raw("ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")
        untracked = {}
        for name in filter(None, names):
            target = path / name
            if target.is_symlink() or not target.is_file(): raise ACPError("unsafe untracked file")
            untracked[name] = base64.b64encode(target.read_bytes()).decode()
        payload = {"staged": base64.b64encode(staged).decode(), "unstaged": base64.b64encode(unstaged).decode(),
                   "untracked": untracked}
        if SECRET.search(staged + unstaged + b"".join(base64.b64decode(v) for v in untracked.values())):
            raise ACPError("possible secret in checkpoint", 5)
        cid = str(uuid.uuid4())
        record = {"checkpoint_id": cid, "workspace_id": workspace_id, "session_id": session_id,
                  "reason": reason, "head": git(path, "rev-parse", "HEAD"),
                  "branch": workspace["branch"], "payload": payload, "created_at": utc()}
        record["sha256"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
        self.s.publish(f"checkpoints/{cid}.json", record)
        audit(self.s, workspace["agent_id"], "accc.checkpoint.create", "ok", checkpoint_id=cid)
        return {k: v for k, v in record.items() if k != "payload"}

    def verify(self, checkpoint_id: str) -> dict:
        record = self.s.read(f"checkpoints/{safe_id(checkpoint_id)}.json")
        expected = record["sha256"]
        actual = hashlib.sha256(json.dumps({k: v for k, v in record.items() if k != "sha256"}, sort_keys=True).encode()).hexdigest()
        return {"checkpoint_id": checkpoint_id, "valid": expected == actual}

    def list(self) -> list[dict]:
        return [{k: v for k, v in r.items() if k != "payload"} for r in self.s.list("checkpoints")]
