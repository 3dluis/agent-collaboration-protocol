import subprocess
from pathlib import Path
from acp.storage import ACPError

PROTECTED = ("main", "master", "production", "release/")

def git(repo: Path, *args: str, check: bool = True) -> str:
    p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    if check and p.returncode: raise ACPError(p.stderr.strip() or "Git operation failed", 3)
    return p.stdout.strip()

def ref_oid(repo: Path, branch: str) -> str:
    if git(repo, "check-ref-format", "--branch", branch) != branch:
        raise ACPError("invalid branch")
    return git(repo, "rev-parse", "--verify", "refs/heads/" + branch)

def protected(branch: str, patterns: list[str] | None = None) -> bool:
    rules = patterns or list(PROTECTED)
    return any(branch == item or (item.endswith("/") and branch.startswith(item)) for item in rules)
