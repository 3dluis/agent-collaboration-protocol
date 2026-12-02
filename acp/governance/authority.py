"""Exact scope/category/risk authority, without implicit seniority inheritance."""
from acp.storage import ACPError
from .roles import roles_for

RISK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
SESSION_MODES = {"OBSERVE_ONLY", "ADVISORY", "DELEGATED", "HUMAN_APPROVAL_REQUIRED", "AUTONOMOUS"}

def resolve(config: dict, category: str, scope: str, risk: str) -> dict:
    if config["mode"] == "DISABLED":
        return {"enabled": False, "principals": [], "sessions": [], "human_required": False}
    if risk not in RISK: raise ACPError("invalid risk")
    entries = config.get("authority_matrix", {}).get(category, [])
    matches = [e for e in entries if (e["scope"] == scope or (e["scope"].endswith("/*") and scope.startswith(e["scope"][:-1])))
               and RISK[risk] <= RISK[e.get("max_risk", "LOW")]]
    if not matches: raise ACPError("no authority for decision", 5)
    principals = set()
    human_required = risk in ("HIGH", "CRITICAL")
    for entry in matches:
        principals.update(entry.get("principals", []))
        for principal in config.get("users", {}):
            if roles_for(config, principal) & set(entry.get("roles", [])):
                principals.add(principal)
        human_required |= bool(entry.get("human_required", False))
    return {"enabled": True, "principals": sorted(principals), "human_required": human_required,
            "sessions": [sid for sid, mode in config.get("session_modes", {}).items()
                         if mode in ("DELEGATED", "AUTONOMOUS")]}

def effective(config: dict, session: dict, category: str, scope: str, risk: str) -> dict:
    authority = resolve(config, category, scope, risk)
    mode = config.get("session_modes", {}).get(session["session_id"], "ADVISORY")
    if mode not in SESSION_MODES: raise ACPError("invalid session authority mode")
    allowed = session["principal"] in authority["principals"] and mode in ("DELEGATED", "AUTONOMOUS")
    if authority["human_required"]: allowed = False
    return {**authority, "session_mode": mode, "can_resolve": allowed}
