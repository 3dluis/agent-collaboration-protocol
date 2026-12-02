from acp.storage import ACPError
from .quorum import required

MINIMUM = {"LOW": {"kind": "TWO_EYES", "human_required": 0},
           "MEDIUM": {"kind": "FOUR_EYES", "human_required": 0},
           "HIGH": {"kind": "SIX_EYES", "human_required": 1},
           "CRITICAL": {"kind": "EIGHT_EYES", "human_required": 2}}

def enforce_floor(risk: str, proposed: dict) -> dict:
    minimum = MINIMUM[risk]
    if required(proposed) < required(minimum) or int(proposed.get("human_required", 0)) < minimum["human_required"]:
        raise ACPError("approval policy below risk floor", 5)
    return proposed
