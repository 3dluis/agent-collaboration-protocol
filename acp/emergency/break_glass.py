"""Optional, narrow emergency exception; disabled and fail-closed by default."""
import time
import uuid

from acp.core import audit, own_agent
from acp.execution.gate import ExecutionGate
from acp.guardrails import catalog
from acp.storage import ACPError, Storage, safe_id, utc
from .classification import policy

NON_EXCEPTABLE = {x["id"] for x in catalog() if x["classification"] == "CORE"}
NON_EXCEPTABLE |= {"GR-SEC-002", "GR-SEC-003", "GR-SEC-004", "GR-GIT-006", "GR-GIT-007"}

class BreakGlass:
    def __init__(self, s: Storage): self.s = s

    def request(self, actor: str, incident_id: str, operation: str, scope: str,
                justification: str, guardrails: list[str], ttl: int = 900) -> dict:
        if not policy().get("break_glass_enabled", False): raise ACPError("break glass disabled by policy", 5)
        agent = own_agent(self.s, actor)
        self.s.read(f"changes/incidents/{safe_id(incident_id)}.json")
        if not operation or not scope or not justification.strip() or not 1 <= ttl <= 3600:
            raise ACPError("invalid break-glass request")
        known = {x["id"] for x in catalog()}
        if set(guardrails) - known or set(guardrails) & NON_EXCEPTABLE:
            raise ACPError("guardrail cannot be excepted", 5)
        rid = str(uuid.uuid4())
        record = {"request_id": rid, "incident_id": incident_id, "actor": actor,
                  "principal": agent["os_identity"], "session_id": agent["session_id"],
                  "operation": operation, "scope": scope, "justification": justification,
                  "guardrails": sorted(set(guardrails)), "ttl": ttl,
                  "state": "PENDING_APPROVAL", "created_at": utc(), "revision": 0}
        self.s.publish(f"changes/break-glass/{rid}.json", record)
        audit(self.s, actor, "change.break_glass.request", "ok", request_id=rid)
        return record

    def activate(self, request_id: str, actor: str, authorization_id: str) -> dict:
        agent = own_agent(self.s, actor)
        if not policy().get("break_glass_enabled", False): raise ACPError("break glass disabled by policy", 5)
        ExecutionGate(self.s).validate(authorization_id, actor, "break_glass.activate", request_id)
        def change(record):
            if record["actor"] != actor or record["session_id"] != agent["session_id"]:
                raise ACPError("request owner mismatch", 5)
            if record["state"] != "PENDING_APPROVAL": raise ACPError("request already processed", 3)
            record["state"] = "ACTIVE"; record["authorization_id"] = authorization_id
            record["expires_epoch"] = time.time() + record["ttl"]
            record["activated_at"] = utc()
            return record
        result = self.s.mutate(f"changes/break-glass/{safe_id(request_id)}.json", change)
        audit(self.s, actor, "change.break_glass.activate", "ok", request_id=request_id)
        return result

    def validate(self, request_id: str, actor: str, operation: str, scope: str) -> dict:
        agent = own_agent(self.s, actor)
        record = self.s.read(f"changes/break-glass/{safe_id(request_id)}.json")
        if (record["state"] != "ACTIVE" or record["session_id"] != agent["session_id"]
                or record["operation"] != operation or record["scope"] != scope
                or time.time() >= record.get("expires_epoch", 0)):
            raise ACPError("break-glass authority invalid or expired", 5)
        ExecutionGate(self.s).validate(record["authorization_id"], actor, "break_glass.activate", request_id)
        return record

    def revoke(self, request_id: str, actor: str) -> dict:
        agent = own_agent(self.s, actor)
        def change(record):
            if record["principal"] != agent["os_identity"]: raise ACPError("request owner mismatch", 5)
            if record["state"] != "ACTIVE": raise ACPError("request not active", 3)
            record["state"] = "REVOKED"; record["revoked_at"] = utc()
            return record
        return self.s.mutate(f"changes/break-glass/{safe_id(request_id)}.json", change)
