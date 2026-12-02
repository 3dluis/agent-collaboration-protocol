"""Immutable artifact versions with canonical file hashes."""
from pathlib import Path
import uuid

from acp.core import audit, own_agent
from acp.risk.classification import classify
from acp.storage import ACPError, Storage, utc
from .manifest import build

TYPES = set("IMPLEMENTATION_PLAN DEVELOPMENT_PLAN TEST_PLAN OPENSPEC_CHANGE FUNCTIONAL_REQUIREMENT TECHNICAL_SPECIFICATION ARCHITECTURE_DESIGN ARCHITECTURE_DECISION API_CONTRACT DATABASE_SCHEMA DATABASE_MIGRATION SECURITY_DESIGN SECURITY_POLICY ACCESS_CONTROL_CHANGE INFRASTRUCTURE_CHANGE DEPLOYMENT_PLAN PRODUCTION_DEPLOYMENT GIT_MERGE_REQUEST RISK_ACCEPTANCE POLICY_EXCEPTION DESTRUCTIVE_OPERATION".split())

class Artifacts:
    def __init__(self, s: Storage): self.s = s

    def register(self, agent_id: str, artifact_type: str, root: Path, paths: list[str], *,
                 factors: dict | None = None, proposed_risk: str = "LOW", commit: str | None = None) -> dict:
        agent = own_agent(self.s, agent_id)
        if artifact_type not in TYPES and not artifact_type.startswith("X_"):
            raise ACPError("unknown artifact type")
        manifest = build(root, paths)
        aid = str(uuid.uuid4())
        record = {"artifact_id": aid, "version": 1, "artifact_type": artifact_type,
                  "author_agent": agent_id, "author_principal": agent["os_identity"],
                  "session_id": agent["session_id"], "root": str(Path(root).resolve()),
                  "manifest": manifest, "sha256": manifest["sha256"],
                  "risk": classify(artifact_type, factors or {}, proposed_risk), "commit": commit,
                  "state": "DRAFT", "created_at": utc(), "revision": 0}
        self.s.publish(f"artifacts/registry/{aid}.json", record)
        audit(self.s, agent_id, "artifact.register", "ok", artifact_id=aid)
        return record

    def update(self, artifact_id: str, agent_id: str, paths: list[str]) -> dict:
        agent = own_agent(self.s, agent_id)
        with self.s.guard("artifact-" + artifact_id[:24]):
            current = self.s.read(f"artifacts/registry/{artifact_id}.json")
            if current["author_principal"] != agent["os_identity"]:
                raise ACPError("artifact belongs to another principal", 5)
            manifest = build(Path(current["root"]), paths)
            if manifest["sha256"] == current["sha256"]: return current
            self.s.publish(f"artifacts/versions/{artifact_id}-{current['version']}.json", current)
            updated = self.s.mutate(f"artifacts/registry/{artifact_id}.json",
                                    lambda x: {**x, "version": x["version"] + 1,
                                               "manifest": manifest, "sha256": manifest["sha256"],
                                               "state": "DRAFT", "updated_at": utc()})
            for request in self.s.list("approvals/requests"):
                if request["artifact_id"] == artifact_id and request["state"] not in ("REJECTED", "INVALIDATED"):
                    self.s.mutate(f"approvals/requests/{request['request_id']}.json",
                                  lambda x: {**x, "state": "INVALIDATED", "invalidated_at": utc()})
        audit(self.s, agent_id, "artifact.update", "ok", artifact_id=artifact_id, version=updated["version"])
        return updated
