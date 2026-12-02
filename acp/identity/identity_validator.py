from .domain_identity import principal
from .os_identity import resolve
from acp.storage import ACPError

def validate_claim(record: dict) -> None:
    current = resolve()
    if record.get("principal") != principal(current):
        raise ACPError("identity claim does not match authenticated process", 5)
