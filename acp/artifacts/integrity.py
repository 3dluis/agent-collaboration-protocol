from pathlib import Path
from .manifest import build

def verify(root: Path, manifest: dict) -> bool:
    try:
        current = build(root, [x["path"] for x in manifest["files"]])
    except Exception:
        return False
    return current["sha256"] == manifest["sha256"]
