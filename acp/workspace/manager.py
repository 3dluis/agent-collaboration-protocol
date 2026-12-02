"""Create one editable Git worktree per ACP session/task."""
from pathlib import Path
import re
import subprocess
import uuid

from acp.core import audit, identity
from acp.identity.authorization import require_owner
from acp.storage import ACPError, Storage, safe_id, utc
from .isolation import choose

def git(cwd: Path, *args: str) -> str:
    p = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True)
    if p.returncode: raise ACPError(p.stderr.strip() or "git command failed", 3)
    return p.stdout.strip()

class WorkspaceManager:
    def __init__(self, s: Storage, repo: Path | None = None):
        self.s = s
        self.repo = Path(repo or Path.cwd()).resolve()

    def create(self, session_id: str, task_id: str, *, base: str = "HEAD", root: Path | None = None,
               isolation: str = "auto", branch_kind: str = "feature") -> dict:
        if branch_kind not in {"feature", "hotfix"}: raise ACPError("invalid branch kind")
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        require_owner(session)
        from acp.tasks.lookup import owned
        task, distributed = owned(self.s, task_id, session, for_write=True)
        repo_root = Path(git(self.repo, "rev-parse", "--show-toplevel"))
        from acp.git.guardian import policy as branch_policy
        pinned_policy = branch_policy(repo_root)
        common = Path(git(self.repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        base_oid = git(self.repo, "rev-parse", "--verify", base + "^{commit}")
        case_id = task.get("case_id") if distributed else None
        ot_case = re.fullmatch(r"OT-[0-9]+", case_id or "", re.ASCII)
        official_branch = f"{branch_kind}/{case_id}" if ot_case else None
        if official_branch:
            official_oid = git(repo_root, "rev-parse", "--verify",
                               "refs/heads/" + official_branch + "^{commit}")
            if base != "HEAD" and base_oid != official_oid:
                raise ACPError("workspace base differs from official OT branch", 5)
            base_oid = official_oid
            target_oid = git(repo_root, "rev-parse", "--verify",
                             "refs/heads/" + pinned_policy["target_branch"] + "^{commit}")
            ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", target_oid, official_oid],
                                      cwd=repo_root, capture_output=True)
            if ancestor.returncode: raise ACPError("official OT branch does not descend from target", 5)
            from acp.locking.hierarchy import covers
            from acp.development_cases.manager import Cases
            case = Cases(self.s).read(case_id)
            changed = git(repo_root, "diff", "--name-only", target_oid, official_oid).splitlines()
            if any(not any(covers(scope, "file:" + path.casefold()) for scope in case["resources"])
                   for path in changed):
                raise ACPError("official OT branch includes changes outside case scope", 5)
        else:
            official_oid = None
        from acp.consistency.policy_epoch import PolicyEpoch
        policy_epoch = PolicyEpoch(self.s, repo_root).current()
        selected = choose(session, self.s.list("sessions"), isolation)
        target_root = Path(root or (Path.home() / ".acp-clones" if selected == "clone" else common.parent / ".acp-worktrees")).resolve()
        if not target_root.is_absolute(): raise ACPError("worktree root must be absolute")
        target = target_root / (session_id + "-" + task_id[:8])
        branch = (f"acp/{case_id}/{session_id.rsplit('-', 1)[-1]}/{task_id[:8]}"
                  if ot_case else "acp/" + session_id + "/" + task_id[:8])
        git(repo_root, "check-ref-format", "--branch", branch)
        vector_id = None
        if distributed:
            from acp.consistency.vector import ProjectStateVector
            dependencies = [r for r in task.get("resources", []) if r.startswith(("file:", "dir:"))]
            dependencies.append("policy:core")
            dependencies.append("policy:authority")
            if official_branch: dependencies.append("git:refs/heads/" + official_branch)
            vector_id = ProjectStateVector(self.s, repo_root).capture(
                dependencies=sorted(set(dependencies)))["vector_id"]
        with self.s.guard("workspace-table"):
            selected = choose(session, self.s.list("sessions"), isolation)
            if any(x.get("session_id") == session_id and x.get("state") == "ACTIVE" for x in self.s.list("workspaces")):
                raise ACPError("session already has an active worktree", 3)
            if target.exists(): raise ACPError("worktree path already exists", 3)
            if selected == "worktree":
                git(repo_root, "worktree", "add", "-b", branch, str(target), base_oid)
                actual_common = common
            else:
                git(repo_root, "clone", "--no-local", "--no-checkout", str(repo_root), str(target))
                git(target, "checkout", "-b", branch, base_oid)
                actual_common = target / ".git"
            wid = str(uuid.uuid4())
            record = {"workspace_id": wid, "session_id": session_id, "agent_id": session["agent_id"],
                      "task_id": task_id, "path": str(target), "branch": branch, "base_commit": base_oid,
                      "case_id": task.get("case_id") if distributed else None,
                      "official_branch": official_branch, "official_oid": official_oid,
                      "context_vector_id": vector_id,
                      "policy_epoch": policy_epoch["epoch"],
                      "policy_epoch_sha256": policy_epoch["sha256"],
                      "distributed_task": distributed,
                      "repo": str(repo_root if selected == "worktree" else target),
                      "source_repo": str(repo_root),
                      "git_common_dir": str(actual_common), "isolation": selected, "state": "ACTIVE",
                      "target_branch": pinned_policy["target_branch"],
                      "branch_policy_hash": pinned_policy["_sha256"],
                      "created_at": utc(), "revision": 0}
            self.s.publish(f"workspaces/{wid}.json", record)
        audit(self.s, session["agent_id"], "accc.workspace.create", "ok", workspace_id=wid)
        return record

    def list(self) -> list[dict]: return self.s.list("workspaces")

    def current(self, path: Path | None = None) -> dict:
        here = Path(path or Path.cwd()).resolve()
        matches = [x for x in self.list() if Path(x["path"]).resolve() == here and x["state"] == "ACTIVE"]
        if len(matches) != 1: raise ACPError("current directory is not an active ACP worktree", 3)
        return matches[0]

    def validate(self, workspace_id: str, session_id: str, *, for_write: bool = False) -> dict:
        record = self.s.read(f"workspaces/{safe_id(workspace_id)}.json")
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        require_owner(session)
        if record["session_id"] != session_id or record["state"] != "ACTIVE":
            raise ACPError("workspace not owned by active session", 5)
        if for_write:
            if not record.get("policy_epoch") or not record.get("policy_epoch_sha256"):
                raise ACPError("workspace lacks verified policy generation", 5)
            from acp.consistency.policy_epoch import PolicyEpoch
            PolicyEpoch(self.s, Path(record["source_repo"])).validate(
                record["policy_epoch"], record["policy_epoch_sha256"])
        if record.get("distributed_task"):
            from acp.tasks.lookup import owned
            task, distributed = owned(self.s, record["task_id"], session, for_write=for_write)
            if not distributed or task.get("case_id") != record["case_id"]:
                raise ACPError("workspace case authority invalid", 5)
            if for_write and record.get("context_vector_id"):
                from acp.consistency.vector import ProjectStateVector
                report = ProjectStateVector(self.s, Path(record["source_repo"])).compare(
                    record["context_vector_id"])
                if report["status"] != "CURRENT":
                    raise ACPError("workspace context invalidated: " + ", ".join(report["affected"]), 5)
        path = Path(record["path"])
        if not path.is_dir() or git(path, "branch", "--show-current") != record["branch"]:
            raise ACPError("worktree branch/path changed", 3)
        if git(path, "rev-parse", "--path-format=absolute", "--git-common-dir") != record["git_common_dir"]:
            raise ACPError("worktree Git repository changed", 3)
        from acp.git.guardian import inspect
        if not inspect(self.s, workspace_id)["valid"]:
            raise ACPError("branch pin or policy changed", 5)
        return record

    def release(self, workspace_id: str, session_id: str) -> dict:
        self.validate(workspace_id, session_id)
        return self.s.mutate(f"workspaces/{safe_id(workspace_id)}.json",
                             lambda x: {**x, "state": "RELEASED", "released_at": utc()})
