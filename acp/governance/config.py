import json
from pathlib import Path

from acp.storage import ACPError

MODES = {"DISABLED", "FLAT", "HIERARCHICAL", "DOMAIN_BASED", "COMMITTEE", "HYBRID"}

def load(repo: Path | None = None) -> dict:
    base = Path(repo or Path.cwd())
    path = base / "config/acp/governance.json"
    if not path.exists():
        return {"version": 1, "mode": "DISABLED", "users": {}, "authority_matrix": {},
                "session_modes": {}, "escalation": {}, "approval_policies": {}}
    try: data = json.loads(path.read_text())
    except (ValueError, OSError) as exc: raise ACPError(f"invalid governance config: {exc}") from exc
    if data.get("mode") not in MODES or data.get("version") != 1:
        raise ACPError("unsupported governance config")
    return data
