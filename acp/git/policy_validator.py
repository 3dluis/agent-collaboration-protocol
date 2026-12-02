from pathlib import Path
from acp.storage import ACPError
from .branch_manager import protected

def require_integration_target(repo: Path, branch: str, patterns: list[str] | None = None) -> None:
    if protected(branch, patterns): raise ACPError("protected branch requires provider PR and human policy", 5)
