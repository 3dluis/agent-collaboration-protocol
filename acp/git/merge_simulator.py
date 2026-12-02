import subprocess
from pathlib import Path

def simulate(repo: Path, target_oid: str, source_oid: str) -> dict:
    p = subprocess.run(["git", "merge-tree", "--write-tree", target_oid, source_oid],
                       cwd=repo, capture_output=True, text=True)
    return {"clean": p.returncode == 0, "tree": p.stdout.splitlines()[0] if p.returncode == 0 else None,
            "details": p.stderr.strip() if p.returncode else ""}
