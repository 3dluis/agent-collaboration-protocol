from acp.storage import ACPError

LEVELS = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}
FACTORS = {"functional", "architecture", "security", "privacy", "data_integrity", "availability",
           "reversibility", "dependencies", "scope", "other_teams", "production", "compliance", "recovery"}
TYPE_FLOORS = {"PRODUCTION_DEPLOYMENT": "HIGH", "DATABASE_MIGRATION": "HIGH",
               "SECURITY_POLICY": "CRITICAL", "ACCESS_CONTROL_CHANGE": "CRITICAL",
               "DESTRUCTIVE_OPERATION": "CRITICAL", "POLICY_EXCEPTION": "CRITICAL"}

def classify(artifact_type: str, factors: dict[str, str], proposed: str = "LOW") -> dict:
    if proposed not in LEVELS or set(factors) - FACTORS or any(v not in LEVELS for v in factors.values()):
        raise ACPError("invalid risk assessment")
    score = max([LEVELS[proposed], LEVELS[TYPE_FLOORS.get(artifact_type, "LOW")],
                 *(LEVELS[v] for v in factors.values())])
    level = next(k for k, v in LEVELS.items() if v == score)
    return {"level": level, "factors": factors, "proposed": proposed, "policy_floor": TYPE_FLOORS.get(artifact_type, "LOW")}
