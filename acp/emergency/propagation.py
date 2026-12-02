"""Read-only forward/backport assessment; never applies a cherry-pick."""
import subprocess
import uuid
from pathlib import Path

from acp.core import audit, own_agent
from acp.git.branch_manager import git, ref_oid
from acp.storage import ACPError, Storage, safe_id, utc

class Propagation:
    def __init__(self, s: Storage): self.s = s

    def plan(self, change_id: str, actor: str, repo: Path, target_branch: str) -> dict:
        agent = own_agent(self.s, actor)
        change = self.s.read(f"changes/records/{safe_id(change_id)}.json")
        if change["principal"] != agent["os_identity"] or change["state"] not in ("INTEGRATED", "POST_REVIEW", "CLOSED"):
            raise ACPError("change not eligible for propagation", 5)
        source = change.get("candidate_oid")
        if not source: raise ACPError("source commit not recorded", 3)
        repo = repo.resolve(strict=True)
        target = ref_oid(repo, target_branch)
        merged = subprocess.run(["git", "merge-base", "--is-ancestor", source, target], cwd=repo)
        already_contained = merged.returncode == 0
        cherry = subprocess.run(["git", "cherry", target, source], cwd=repo, capture_output=True, text=True)
        if cherry.returncode: raise ACPError("cannot compare change for propagation", 3)
        equivalent = already_contained or any(line.startswith("- ") and source in line for line in cherry.stdout.splitlines())
        pid = str(uuid.uuid4())
        record = {"propagation_id": pid, "change_id": change_id, "source_oid": source,
                  "target_branch": target_branch, "target_oid": target, "already_contained": already_contained,
                  "patch_equivalent": equivalent, "state": "ASSESSMENT_ONLY", "actor": actor,
                  "created_at": utc()}
        self.s.publish(f"changes/propagation/{pid}.json", record)
        audit(self.s, actor, "change.propagation.plan", "ok", propagation_id=pid)
        return record
