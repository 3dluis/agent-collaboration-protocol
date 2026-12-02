from pathlib import Path
from acp.conflicts.semantic import analyze

def language(path: str) -> str:
    suffix = Path(path).suffix.lower()
    return {".py": "python", ".json": "json"}.get(suffix, "unsupported")

def analyze_file(path: str, base: str, ours: str, theirs: str) -> dict:
    return analyze(language(path), base, ours, theirs)
