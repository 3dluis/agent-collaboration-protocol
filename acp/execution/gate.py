import uuid
from pathlib import Path

from acp.artifacts.integrity import verify
from acp.core import own_agent, audit
from acp.storage import ACPError, Storage, safe_id, utc
from acp.approvals.quorum import evaluate

class ExecutionGate:
    def __init__(self, s: Storage): self.s = s

    def authorize(self, request_id: str, actor: str, operation: str, scope: str) -> dict:
        agent = own_agent(self.s, actor)
        request = self.s.read(f"approvals/requests/{safe_id(request_id)}.json")
        artifact = self.s.read(f"artifacts/registry/{request['artifact_id']}.json")
        if request["operation"] != operation or request["scope"] != scope:
            raise ACPError("operation or scope was not approved", 5)
        if agent["os_identity"] != request["author_principal"]:
            raise ACPError("executor differs from approved author", 5)
        if request["state"] != "APPROVED" or not evaluate(request["policy"], request["votes"], request["author_principal"])["satisfied"]:
            raise ACPError("approval quorum missing", 5)
        if (artifact["sha256"] != request["artifact_hash"] or artifact["version"] != request["artifact_version"]
                or not verify(Path(artifact["root"]), artifact["manifest"])):
            raise ACPError("approved artifact changed", 3)
        token = str(uuid.uuid4())
        record = {"authorization_id": token, "request_id": request_id, "artifact_id": artifact["artifact_id"],
                  "artifact_hash": artifact["sha256"], "operation": operation, "scope": scope,
                  "actor_session": agent["session_id"], "policy_hash": request["policy_hash"],
                  "created_at": utc(), "state": "ACTIVE"}
        self.s.publish(f"execution/authorizations/{token}.json", record)
        audit(self.s, actor, "execution.authorize", "ok", authorization_id=token)
        return record

    def validate(self, authorization_id: str, actor: str, operation: str, scope: str) -> dict:
        agent = own_agent(self.s, actor)
        return self.validate_record(authorization_id, operation, scope,
                                    actor_session=agent["session_id"])

    def validate_record(self, authorization_id: str, operation: str, scope: str,
                        *, actor_session: str) -> dict:
        record = self.s.read(f"execution/authorizations/{safe_id(authorization_id)}.json")
        if record["state"] != "ACTIVE" or record["operation"] != operation or record["scope"] != scope or record["actor_session"] != actor_session:
            raise ACPError("authorization scope mismatch", 5)
        artifact = self.s.read(f"artifacts/registry/{record['artifact_id']}.json")
        request = self.s.read(f"approvals/requests/{safe_id(record['request_id'])}.json")
        if (request["state"] != "APPROVED" or request["artifact_hash"] != record["artifact_hash"]
                or request["policy_hash"] != record["policy_hash"]
                or not evaluate(request["policy"], request["votes"], request["author_principal"])["satisfied"]):
            raise ACPError("approval no longer valid", 5)
        if not verify(Path(artifact["root"]), artifact["manifest"]) or artifact["sha256"] != record["artifact_hash"]:
            raise ACPError("authorization invalidated by artifact change", 3)
        return record
