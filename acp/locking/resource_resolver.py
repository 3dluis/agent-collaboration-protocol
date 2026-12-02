"""Portable logical resource names shared across worktrees."""
from pathlib import Path, PurePosixPath
import re

from acp.storage import ACPError

KINDS = {"project", "module", "dir", "file", "symbol", "database", "endpoint", "contract", "migration", "config", "deployment"}

def canonical(resource: str, worktree: Path | None = None) -> str:
    if not isinstance(resource, str) or ":" not in resource or len(resource) > 512:
        raise ACPError("resource must be KIND:name")
    kind, value = resource.split(":", 1)
    kind = kind.lower()
    if kind not in KINDS or not value or "\x00" in value:
        raise ACPError("invalid resource")
    value = value.replace("\\", "/")
    if kind in {"dir", "file", "symbol", "module", "config", "migration"}:
        if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
            raise ACPError("absolute resource path not allowed")
        path_part, _, symbol = value.partition("#")
        path = PurePosixPath(path_part)
        if path.is_absolute() or any(p in (".", "..") for p in path.parts):
            raise ACPError("unsafe resource path")
        if worktree:
            cur = worktree
            for part in path.parts:
                cur = cur / part
                if cur.is_symlink(): raise ACPError("symlinked resource path")
        value = path.as_posix() + ("#" + symbol if symbol else "")
    elif not re.fullmatch(r"[A-Za-z0-9_./@#:-]{1,400}", value):
        raise ACPError("invalid logical resource")
    else:
        value = value.strip("/")
    return f"{kind}:{value.casefold()}"
