"""Atomic single-resolution decision lifecycle."""
import hashlib
import json
import uuid

from acp.core import audit, own_agent, event
from acp.governance.authority import resolve, effective
from acp.identity.authorization import require_owner
from acp.storage import ACPError, Storage, safe_id, utc

class Decisions:
    def __init__(self, s: Storage, config: dict): self.s, self.config = s, config

    def request(self, session_id: str, category: str, scope: str, risk: str, context: dict,
                *, task_id: str | None = None, deadline: str | None = None,
                absence_policy: str = "WAIT_INDEFINITELY") -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        require_owner(session)
        from .watcher import POLICIES
        if absence_policy not in POLICIES: raise ACPError("invalid absence policy")
        authority = resolve(self.config, category, scope, risk)
        if not authority["enabled"]: raise ACPError("governance disabled", 3)
        did = str(uuid.uuid4())
        chash = hashlib.sha256(json.dumps(context, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        policy_hash = hashlib.sha256(json.dumps(self.config, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        record = {"decision_id": did, "requester_principal": session["principal"],
                  "requester_session": session_id, "category": category, "scope": scope,
                  "risk": risk, "context": context, "context_hash": chash, "task_id": task_id,
                  "policy_hash": policy_hash,
                  "authority": authority, "eligible_principals": authority["principals"],
                  "deadline": deadline, "absence_policy": absence_policy, "state": "PENDING",
                  "claimed_by": None, "resolution": None, "created_at": utc(), "revision": 0}
        self.s.publish(f"decisions/requests/{did}.json", record)
        for principal in authority["principals"]:
            key = hashlib.sha256(principal.encode()).hexdigest()
            self.s.publish(f"decisions/inbox/{key}-{did}.json", {"decision_id": did, "principal": principal})
        if task_id:
            from acp.core import Tasks
            Tasks(self.s).update(task_id, session["agent_id"], "WAITING_DECISION", decision_id=did)
        audit(self.s, session["agent_id"], "decision.request", "ok", decision_id=did)
        event(self.s, "DECISION_REQUESTED", decision_id=did)
        return record

    def inbox(self, principal: str) -> list[dict]:
        from acp.core import identity
        if principal != identity(): raise ACPError("decision inbox belongs to another principal", 5)
        key = hashlib.sha256(principal.encode()).hexdigest()
        ids = [x["decision_id"] for x in self.s.list("decisions/inbox") if x.get("principal") == principal]
        return [self.s.read(f"decisions/requests/{did}.json") for did in ids
                if self.s.read(f"decisions/requests/{did}.json")["state"] == "PENDING"]

    def claim(self, decision_id: str, session_id: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json"); require_owner(session)
        def change(d):
            if d["state"] != "PENDING" or d["claimed_by"] is not None:
                raise ACPError("decision already claimed or closed", 3)
            if session["principal"] not in d["eligible_principals"]:
                raise ACPError("principal not authorized", 5)
            if not effective(self.config, session, d["category"], d["scope"], d["risk"])["can_resolve"]:
                raise ACPError("session may advise but cannot claim for resolution", 5)
            d["claimed_by"] = session_id
            return d
        result = self.s.mutate(f"decisions/requests/{safe_id(decision_id)}.json", change)
        audit(self.s, session["agent_id"], "decision.claim", "ok", decision_id=decision_id)
        return result

    def resolve(self, decision_id: str, session_id: str, outcome: str, context_hash: str, reason: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json"); require_owner(session)
        if outcome not in ("APPROVED", "REJECTED", "CONDITIONAL", "MORE_INFORMATION_REQUIRED"):
            raise ACPError("invalid decision outcome")
        def change(d):
            if d["state"] != "PENDING" or d["resolution"] is not None:
                raise ACPError("decision already resolved", 3)
            if d["claimed_by"] != session_id: raise ACPError("decision not claimed by session", 5)
            if d["context_hash"] != context_hash: raise ACPError("decision context changed", 3)
            current_policy_hash = hashlib.sha256(json.dumps(self.config, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            if current_policy_hash != d["policy_hash"]: raise ACPError("decision policy changed", 3)
            auth = effective(self.config, session, d["category"], d["scope"], d["risk"])
            if not auth["can_resolve"]: raise ACPError("session lacks decision authority", 5)
            d["resolution"] = {"resolution_id": str(uuid.uuid4()), "outcome": outcome,
                               "principal": session["principal"], "session_id": session_id,
                               "reason": reason, "context_hash": context_hash,
                               "policy_version": self.config["version"], "at": utc()}
            d["state"] = "RESOLVED"
            return d
        result = self.s.mutate(f"decisions/requests/{safe_id(decision_id)}.json", change)
        audit(self.s, session["agent_id"], "decision.resolve", "ok", decision_id=decision_id, outcome=outcome)
        event(self.s, "DECISION_RESOLVED", decision_id=decision_id)
        return result
