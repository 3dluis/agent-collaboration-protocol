"""Run only versioned, project-configured checks; record immutable evidence."""
import hashlib
import json
from pathlib import Path
import subprocess
import uuid

from acp.storage import ACPError, Storage, utc
from acp.workspace.manager import git

def policy(repo: Path, target_oid: str | None = None) -> dict:
    path = repo / "config/acp/integration.json"
    if not path.is_file(): raise ACPError("integration policy missing", 5)
    if target_oid:
        committed = subprocess.run(["git", "show", f"{target_oid}:config/acp/integration.json"],
                                   cwd=repo, capture_output=True)
        if committed.returncode or committed.stdout != path.read_bytes():
            raise ACPError("integration policy differs from target commit", 5)
    data = json.loads(path.read_text())
    checks = data.get("required_checks")
    if not isinstance(checks, dict) or not checks: raise ACPError("integration checks missing", 5)
    data["_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return data

def run(s: Storage, workspace: dict, check_name: str) -> dict:
    repo = Path(workspace["repo"])
    config = policy(repo)
    argv = config["required_checks"].get(check_name)
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
        raise ACPError("check not configured", 5)
    worktree = Path(workspace["path"])
    source = git(worktree, "rev-parse", "HEAD")
    p = subprocess.run(argv, cwd=worktree, capture_output=True, timeout=300)
    rid = str(uuid.uuid4())
    report = {"report_id": rid, "check_name": check_name, "source_oid": source,
              "policy_sha256": config["_sha256"],
              "passed": p.returncode == 0, "exit_code": p.returncode,
              "output_sha256": hashlib.sha256(p.stdout + p.stderr).hexdigest(), "at": utc()}
    s.publish(f"merge-queues/reports/{rid}.json", report)
    return report
