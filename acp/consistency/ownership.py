"""Declared resource owners; activation requires a scoped Execution Gate token."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile

from acp.core import audit, identity
from acp.execution.gate import ExecutionGate
from acp.locking.hierarchy import overlaps, covers
from acp.locking.resource_resolver import canonical
from acp.storage import ACPError, Storage, safe_id, utc


class Ownership:
    def __init__(self, s: Storage, repo: Path):
        self.s, self.repo = s, Path(repo).resolve()
        import subprocess
        result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=self.repo,
                                capture_output=True, text=True)
        if result.returncode or Path(result.stdout.strip()).resolve() != self.repo:
            raise ACPError("ownership registry requires Git root", 5)

    def _session(self, session_id: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in (
                "STALE", "OFFLINE", "TERMINATED", "QUARANTINED"):
            raise ACPError("ownership session not authorized", 5)
        return session

    def _path(self, owner_id: str) -> Path:
        path = self.repo / ".ai" / "ownership" / (safe_id(owner_id) + ".json")
        current = self.repo
        for part in path.relative_to(self.repo).parts:
            current = current / part
            if current.is_symlink(): raise ACPError("symlinked ownership path", 5)
        return path

    def propose(self, session_id: str, owner_id: str, resource: str,
                owner_principal: str, rationale: str) -> dict:
        session = self._session(session_id)
        resource = canonical(resource)
        if not owner_principal or not rationale.strip(): raise ACPError("owner and rationale required")
        path = self._path(owner_id)
        with self.s.guard("resource-ownership"):
            for item in self.s.list("consistency/ownership"):
                if item["owner_id"] == owner_id or overlaps(item["resource"], resource):
                    raise ACPError("ownership identifier or resource scope overlaps", 3)
            if path.exists(): raise ACPError("ownership declaration already exists", 3)
            declaration = {"apiVersion": "acp.cirp/v1", "kind": "ResourceOwnership",
                           "metadata": {"id": owner_id, "owner": owner_principal},
                           "spec": {"resource": resource, "rationale": rationale}}
            raw = json.dumps(declaration, sort_keys=True, indent=2).encode() + b"\n"
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".owner-", dir=path.parent)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(raw); handle.flush(); os.fsync(handle.fileno())
                try: os.link(temporary, path)
                except FileExistsError as exc: raise ACPError("ownership declaration exists", 3) from exc
            finally: Path(temporary).unlink(missing_ok=True)
            record = {"owner_id": owner_id, "resource": resource,
                      "owner_principal": owner_principal, "rationale": rationale,
                      "declaration_sha256": hashlib.sha256(raw).hexdigest(),
                      "state": "PROPOSED", "proposer_session": session_id,
                      "created_at": utc(), "revision": 1}
            self.s.publish(f"consistency/ownership/{owner_id}.json", record)
        audit(self.s, session["agent_id"], "ownership.propose", "ok", owner_id=owner_id)
        return record

    def inspect(self, owner_id: str) -> dict:
        record = self.s.read(f"consistency/ownership/{safe_id(owner_id)}.json")
        raw = self._path(owner_id).read_bytes()
        if hashlib.sha256(raw).hexdigest() != record["declaration_sha256"]:
            raise ACPError("ownership declaration changed", 5)
        declaration = json.loads(raw)
        if (declaration.get("metadata", {}).get("id") != owner_id
                or declaration.get("metadata", {}).get("owner") != record["owner_principal"]
                or declaration.get("spec", {}).get("resource") != record["resource"]):
            raise ACPError("ownership declaration and index differ", 5)
        return {**record, "declaration": declaration}

    def activate(self, owner_id: str, session_id: str, authorization_id: str) -> dict:
        session = self._session(session_id)
        with self.s.guard("resource-ownership"):
            record = self.inspect(owner_id)
            if record["state"] != "PROPOSED": raise ACPError("ownership not awaiting approval", 5)
            ExecutionGate(self.s).validate(authorization_id, session["agent_id"],
                                           "ownership_activate", record["resource"])
            record.pop("declaration")
            record.update({"state": "ACTIVE", "authorization_id": authorization_id,
                           "activated_by_session": session_id,
                           "activated_at": utc(), "revision": record["revision"] + 1})
            self.s.replace(f"consistency/ownership/{owner_id}.json", record)
        audit(self.s, session["agent_id"], "ownership.activate", "ok", owner_id=owner_id)
        return record

    def check(self, session_id: str, resource: str) -> dict:
        session = self._session(session_id)
        resource = canonical(resource)
        matches = []
        for item in self.s.list("consistency/ownership"):
            if covers(item["resource"], resource): matches.append(self.inspect(item["owner_id"]))
        active = [x for x in matches if x["state"] == "ACTIVE"]
        if len(active) > 1: raise ACPError("conflicting active owners", 5)
        if not active:
            return {"resource": resource, "result": "NOT_APPLICABLE", "owner_id": None}
        owner = active[0]
        try:
            ExecutionGate(self.s).validate_record(owner["authorization_id"],
                                                   "ownership_activate", owner["resource"],
                                                   actor_session=owner["activated_by_session"])
        except (ACPError, KeyError):
            raise ACPError("ownership activation cannot be verified", 5)
        if owner["owner_principal"] != session["principal"]:
            raise ACPError("resource owned by another principal", 5)
        return {"resource": resource, "result": "OWNER_MATCH", "owner_id": owner["owner_id"]}
