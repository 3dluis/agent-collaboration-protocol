from acp.storage import ACPError
from .identity_validator import validate_claim

def require_owner(record: dict) -> None:
    validate_claim(record)

def require_role(record: dict, allowed: set[str]) -> None:
    require_owner(record)
    if record.get("role") not in allowed:
        raise ACPError("role not authorized", 5)
