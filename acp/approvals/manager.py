"""Persistent requests and votes bound to one artifact hash."""
import uuid

from acp.artifacts.integrity import verify
from acp.core import audit, own_agent
from pathlib import Path
from acp.storage import ACPError, Storage, digest, safe_id, utc
from .quorum import evaluate
from .policies import enforce_floor

class Approvals:
    def __init__(self, s: Storage): self.s = s

    def request(self, artifact_id: str, agent_id: str, policy: dict, *, operation: str, scope: str) -> dict:
        agent = own_agent(self.s, agent_id)
        artifact = self.s.read(f"artifacts/registry/{safe_id(artifact_id)}.json")
        if artifact["author_agent"] != agent_id: raise ACPError("not artifact author", 5)
        if not operation or not scope or len(operation) > 128 or len(scope) > 512:
            raise ACPError("operation and scope required")
        if not verify(Path(artifact["root"]), artifact["manifest"]):
            raise ACPError("artifact changed before approval request", 3)
        policy = enforce_floor(artifact["risk"]["level"], policy)
        rid = str(uuid.uuid4())
        record = {"request_id": rid, "artifact_id": artifact_id, "artifact_hash": artifact["sha256"],
                  "artifact_version": artifact["version"], "author_principal": agent["os_identity"],
                  "policy": policy, "policy_hash": digest(policy), "operation": operation, "scope": scope,
                  "risk": artifact["risk"], "state": "PENDING_APPROVAL", "votes": [], "created_at": utc(), "revision": 0}
        self.s.publish(f"approvals/requests/{rid}.json", record)
        audit(self.s, agent_id, "approval.request", "ok", request_id=rid, artifact_id=artifact_id)
        return record

    def vote(self, request_id: str, agent_id: str, verdict: str, *, human: bool = False) -> dict:
        agent = own_agent(self.s, agent_id)
        if verdict not in ("APPROVED", "REJECTED", "ABSTAINED"):
            raise ACPError("invalid vote")
        if human: raise ACPError("human vote requires external attestation", 5)
        def change(record):
            if record["state"] not in ("PENDING_APPROVAL", "PARTIALLY_APPROVED"):
                raise ACPError("approval request closed", 3)
            if agent["os_identity"] == record["author_principal"]:
                raise ACPError("maker-checker violation", 5)
            if agent["os_identity"] not in record["policy"].get("approvers", []):
                raise ACPError("principal is not an authorized approver", 5)
            artifact = self.s.read(f"artifacts/registry/{record['artifact_id']}.json")
            if (artifact["sha256"] != record["artifact_hash"] or artifact["version"] != record["artifact_version"]
                    or not verify(Path(artifact["root"]), artifact["manifest"])):
                record["state"] = "INVALIDATED"
                return record
            if any(v["principal"] == agent["os_identity"] for v in record["votes"]):
                raise ACPError("principal already voted", 3)
            record["votes"].append({"vote_id": str(uuid.uuid4()), "agent_id": agent_id,
                                    "session_id": agent["session_id"], "principal": agent["os_identity"],
                                    "verdict": verdict, "human_verified": False, "at": utc()})
            quorum = evaluate(record["policy"], record["votes"], record["author_principal"])
            record["quorum"] = quorum
            record["state"] = "REJECTED" if quorum["rejections"] else ("APPROVED" if quorum["satisfied"] else "PARTIALLY_APPROVED")
            return record
        result = self.s.mutate(f"approvals/requests/{safe_id(request_id)}.json", change)
        audit(self.s, agent_id, "approval.vote", "ok", request_id=request_id, state=result["state"])
        return result
