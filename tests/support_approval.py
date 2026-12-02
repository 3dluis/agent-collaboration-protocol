"""Synthetic approval records for testing verification paths, never human attestation."""
from pathlib import Path

from acp.artifacts.manifest import build
from acp.core import identity


def synthetic_ownership_authorization(storage, repo: Path, session_id: str,
                                      owner_id: str, resource: str, token: str = "test-token") -> None:
    artifact_id = "artifact-" + owner_id
    request_id = "request-" + owner_id
    manifest = build(repo, [f".ai/ownership/{owner_id}.json"])
    storage.publish(f"artifacts/registry/{artifact_id}.json",
                    {"artifact_id": artifact_id, "root": str(repo), "manifest": manifest,
                     "sha256": manifest["sha256"], "version": 1})
    storage.publish(f"approvals/requests/{request_id}.json",
                    {"request_id": request_id, "state": "APPROVED", "artifact_id": artifact_id,
                     "artifact_hash": manifest["sha256"], "policy_hash": "synthetic-policy",
                     "policy": {"kind": "TWO_EYES", "human_required": 0},
                     "votes": [{"principal": "uid:synthetic-reviewer", "verdict": "APPROVED",
                                "human_verified": False}], "author_principal": identity()})
    storage.publish(f"execution/authorizations/{token}.json",
                    {"state": "ACTIVE", "operation": "ownership_activate", "scope": resource,
                     "actor_session": session_id, "artifact_id": artifact_id,
                     "artifact_hash": manifest["sha256"], "request_id": request_id,
                     "policy_hash": "synthetic-policy"})
