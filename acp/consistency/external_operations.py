"""Durable intent ledger for externally executed side effects.

The caller must perform the side effect only after begin() succeeds. An
ambiguous outcome is never retried by this module; an operator must reconcile.
"""
from __future__ import annotations

import hashlib
import time
import uuid

from acp.core import audit, event, identity
from acp.storage import ACPError, Storage, digest, safe_id, utc


class ExternalOperations:
    def __init__(self, s: Storage): self.s = s

    @staticmethod
    def _key(key: str) -> str:
        if not isinstance(key, str) or not key or len(key) > 256:
            raise ACPError("valid idempotency key required")
        return hashlib.sha256(key.encode()).hexdigest()

    def _session(self, session_id: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in (
                "OFFLINE", "STALE", "TERMINATED", "QUARANTINED"):
            raise ACPError("operation session not authorized", 5)
        return session

    def _path(self, key: str) -> str:
        return f"consistency/external-operations/{self._key(key)}.json"

    def prepare(self, session_id: str, *, operation: str, target: str, request: dict,
                idempotency_key: str, authorization_id: str, task_id: str | None = None,
                case_id: str | None = None) -> dict:
        session = self._session(session_id)
        if not operation or not target or not isinstance(request, dict) or not authorization_id:
            raise ACPError("operation, target, request and authorization required")
        path = self._path(idempotency_key)
        fingerprint = digest({"operation": operation, "target": target, "request": request,
                              "session_id": session_id, "task_id": task_id,
                              "case_id": case_id, "authorization_id": authorization_id})
        with self.s.guard("external-" + self._key(idempotency_key)[:24]):
            try: existing = self.s.read(path)
            except ACPError as exc:
                if exc.code != 3: raise
                existing = None
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise ACPError("idempotency key reused with different operation", 5)
                return existing
            record = {"operation_id": str(uuid.uuid4()), "schema_version": 1,
                      "idempotency_key_hash": self._key(idempotency_key),
                      "fingerprint": fingerprint, "session_id": session_id,
                      "runtime_id": session["runtime"]["instance_id"],
                      "principal": identity(), "task_id": task_id, "case_id": case_id,
                      "operation": operation, "target": target, "request": request,
                      "authorization_id": authorization_id, "state": "PREPARED",
                      "created_at": utc(), "updated_at": utc(), "revision": 1,
                      "attempts": 0, "result": None, "evidence": []}
            self.s.publish(path, record)
        audit(self.s, session["agent_id"], "external.prepare", "ok", operation_id=record["operation_id"])
        event(self.s, "EXTERNAL_OPERATION_PREPARED", operation_id=record["operation_id"])
        return record

    def inspect(self, idempotency_key: str) -> dict:
        record = self.s.read(self._path(idempotency_key))
        if record["principal"] != identity(): raise ACPError("operation not visible to principal", 5)
        return record

    def _transition(self, key: str, session_id: str, *, expected: set[str], state: str,
                    result: dict | None = None, evidence: list[str] | None = None,
                    allow_recovery: bool = False) -> dict:
        session = self._session(session_id)
        path = self._path(key)
        with self.s.guard("external-" + self._key(key)[:24]):
            record = self.s.read(path)
            if (record["session_id"] != session_id or record["principal"] != identity()
                    or (not allow_recovery and record["runtime_id"] != session["runtime"]["instance_id"])):
                raise ACPError("operation owned by another runtime", 5)
            if record["state"] == state and state in {"CONFIRMED", "FAILED", "UNKNOWN_OUTCOME", "RECONCILED"}:
                return record
            if record["state"] not in expected:
                raise ACPError("operation transition prohibited; reconcile ambiguous outcome", 5)
            record.update({"state": state, "updated_at": utc(), "revision": record["revision"] + 1})
            if state == "EXECUTING":
                record["attempts"] += 1
                record["started_epoch"] = time.time()
            if result is not None: record["result"] = result
            if evidence is not None: record["evidence"] = evidence
            self.s.replace(path, record)
        event(self.s, "EXTERNAL_OPERATION_" + state, operation_id=record["operation_id"])
        return record

    def begin(self, key: str, session_id: str) -> dict:
        from acp.execution.gate import ExecutionGate
        session = self._session(session_id)
        record = self.inspect(key)
        ExecutionGate(self.s).validate(record["authorization_id"], session["agent_id"],
                                       record["operation"], record["target"])
        return self._transition(key, session_id, expected={"PREPARED"}, state="EXECUTING")

    def finish(self, key: str, session_id: str, *, result: dict, confirmed: bool,
               evidence: list[str]) -> dict:
        if not isinstance(result, dict) or not evidence:
            raise ACPError("result and evidence required")
        return self._transition(key, session_id, expected={"EXECUTING"},
                                state="CONFIRMED" if confirmed else "FAILED",
                                result=result, evidence=evidence)

    def unknown(self, key: str, session_id: str, *, reason: str) -> dict:
        if not reason: raise ACPError("reason required")
        return self._transition(key, session_id, expected={"EXECUTING"},
                                state="UNKNOWN_OUTCOME", result={"reason": reason})

    def reconcile(self, key: str, session_id: str, *, result: dict, evidence: list[str]) -> dict:
        if not isinstance(result, dict) or not evidence:
            raise ACPError("reconciliation evidence required")
        return self._transition(key, session_id, expected={"UNKNOWN_OUTCOME"},
                                state="RECONCILED", result=result, evidence=evidence,
                                allow_recovery=True)
