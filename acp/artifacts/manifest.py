import hashlib
import json
from pathlib import Path

from acp.storage import ACPError

def build(root: Path, paths: list[str]) -> dict:
    root = root.resolve()
    files = []
    for relative in sorted(set(paths)):
        p = Path(relative)
        if p.is_absolute() or any(part in (".", "..") for part in p.parts):
            raise ACPError("artifact path traversal")
        target = root / p
        if target.is_symlink() or not target.is_file() or root not in target.resolve().parents:
            raise ACPError("artifact file missing or unsafe")
        data = target.read_bytes()
        files.append({"path": p.as_posix(), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    if not files: raise ACPError("artifact needs files")
    raw = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    return {"files": files, "sha256": hashlib.sha256(raw).hexdigest()}
