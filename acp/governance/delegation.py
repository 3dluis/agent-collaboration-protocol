"""Delegations are proposals until an external authority attests activation."""
import uuid
from acp.core import audit
from acp.identity.os_identity import resolve
from acp.identity.domain_identity import principal
from acp.storage import ACPError, Storage, utc

def propose(s: Storage, delegate: str, scopes: list[str], max_risk: str, reason: str) -> dict:
    owner = principal(resolve())
    if not scopes or not reason: raise ACPError("delegation scope and reason required")
    did = str(uuid.uuid4())
    record = {"delegation_id": did, "grantor": owner, "delegate": delegate,
              "scopes": scopes, "max_risk": max_risk, "reason": reason,
              "state": "PROPOSED", "created_at": utc(), "revision": 0}
    s.publish(f"governance/delegations/{did}.json", record)
    audit(s, owner, "governance.delegation.propose", "ok", delegation_id=did)
    return record
