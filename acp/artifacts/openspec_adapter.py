from pathlib import Path

def discover(root: Path) -> dict:
    root = root.resolve()
    candidates = [p for p in (root / "openspec", root / ".openspec") if p.is_dir()]
    if not candidates: return {"detected": False, "reason": "OpenSpec directory not found"}
    base = candidates[0]
    files = sorted(str(p.relative_to(root)) for p in base.rglob("*") if p.is_file() and not p.is_symlink())
    return {"detected": True, "root": str(base), "files": files,
            "structure": sorted({str(Path(x).parent) for x in files})}
