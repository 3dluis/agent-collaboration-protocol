"""Default conservative compatibility matrix."""
from acp.storage import ACPError

MODES = {"READ", "INTENT_WRITE", "SHARED_WRITE", "EXCLUSIVE_WRITE", "INTEGRATION", "MAINTENANCE"}
ALIASES = {"shared": "READ", "exclusive": "EXCLUSIVE_WRITE"}
DEFAULT_COMPATIBLE = {
    frozenset(("READ", "READ")),
    frozenset(("READ", "INTENT_WRITE")),
    frozenset(("INTENT_WRITE", "INTENT_WRITE")),
}

def normalize(mode: str) -> str:
    result = ALIASES.get(mode, mode.upper())
    if result not in MODES: raise ACPError("invalid lock mode")
    return result

def compatible(first: str, second: str, policy: set[frozenset[str]] | None = None) -> bool:
    return frozenset((normalize(first), normalize(second))) in (policy or DEFAULT_COMPATIBLE)
