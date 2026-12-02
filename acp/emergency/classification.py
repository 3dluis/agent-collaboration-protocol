"""Independent deterministic risk and urgency classification."""
import json
from pathlib import Path

from acp.risk.classification import LEVELS
from acp.storage import ACPError

URGENCY = {"LOW": 0, "NORMAL": 1, "HIGH": 2, "URGENT": 3, "CRITICAL": 4}
RISK_FACTORS = {"functional", "architecture", "security", "privacy", "data_integrity",
                "availability", "reversibility", "dependencies", "scope", "other_teams",
                "production", "compliance", "recovery"}

def policy() -> dict:
    return json.loads((Path(__file__).resolve().parents[2] / "config/acp/emergency.json").read_text())

def classify(change_type: str, factors: dict[str, str], proposed_risk: str = "LOW",
             proposed_urgency: str = "NORMAL", *, environment: str = "development") -> dict:
    p = policy()
    if change_type not in p["risk_floors"] or proposed_risk not in LEVELS or proposed_urgency not in URGENCY:
        raise ACPError("invalid change classification")
    if not isinstance(factors, dict) or set(factors) - RISK_FACTORS or any(x not in LEVELS for x in factors.values()):
        raise ACPError("invalid change risk factors")
    if environment not in ("development", "test", "staging", "production"):
        raise ACPError("invalid environment")
    floor = p["risk_floors"][change_type]
    score = max([LEVELS[floor], LEVELS[proposed_risk],
                 LEVELS["HIGH"] if environment == "production" else 0,
                 *(LEVELS[x] for x in factors.values())])
    risk = next(k for k, value in LEVELS.items() if value == score)
    return {"change_type": change_type, "risk": risk, "urgency": proposed_urgency,
            "policy_floor": floor, "factors": factors, "environment": environment,
            "priority": URGENCY[proposed_urgency] * 2 + 1}
