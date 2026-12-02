"""Database object change plans with global collision and execution evidence checks.

This module never opens a DB connection or executes DDL. It coordinates
declared changes and accepts APPLIED only after an authorized external ledger
entry was confirmed by the integration that performed the operation.
"""
from __future__ import annotations

import re

from acp.consistency.external_operations import ExternalOperations
from acp.core import audit, event, identity
from acp.locking.lease_manager import LeaseManager
from acp.storage import ACPError, Storage, safe_id, utc

OBJECT_TYPES = {"TABLE", "VIEW", "MATERIALIZED_VIEW", "PACKAGE", "PROCEDURE",
                "FUNCTION", "TRIGGER", "JOB", "GRANT", "SYNONYM", "SEQUENCE",
                "CONSTRAINT", "INDEX", "SCHEMA", "OTHER"}
STATES = {"PROPOSED", "WAITING_DEPENDENCY", "RESERVED", "APPLIED", "CANCELLED"}
_PART = re.compile(r"^[A-Za-z0-9_.#$-]{1,100}$")


def object_id(engine: str, environment: str, instance: str, schema: str,
              object_type: str, name: str) -> str:
    fields = (engine, environment, instance, schema, object_type, name)
    if not all(isinstance(x, str) and _PART.fullmatch(x) for x in fields):
        raise ACPError("invalid database object identity")
    if object_type.upper() not in OBJECT_TYPES: raise ACPError("unsupported database object type")
    return "database:" + ":".join(x.casefold() for x in fields)


class DatabaseChanges:
    def __init__(self, s: Storage): self.s = s

    def _session(self, session_id: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in (
                "STALE", "OFFLINE", "DISCONNECTED", "TERMINATED", "QUARANTINED"):
            raise ACPError("database change session invalid", 5)
        return session

    def register(self, session_id: str, change_id: str, *, engine: str,
                 environment: str, instance: str, schema: str, object_type: str,
                 name: str, proposed_change: str, initial_state: str,
                 sequence: int, preconditions: list[str], postconditions: list[str],
                 dependencies: list[str], compatibility: str, tests: list[str],
                 recovery: str, case_id: str | None = None,
                 task_id: str | None = None) -> dict:
        session = self._session(session_id)
        if not isinstance(change_id, str): raise ACPError("invalid database change ID")
        change_id = safe_id(change_id)
        resource = object_id(engine, environment, instance, schema, object_type, name)
        if (not all(isinstance(x, str) for x in (proposed_change, initial_state, recovery))
                or not proposed_change.strip() or not initial_state.strip() or not recovery.strip()
                or not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 1
                or not isinstance(dependencies, list) or len(set(dependencies)) != len(dependencies)
                or not all(isinstance(x, str) and safe_id(x) for x in dependencies)
                or change_id in dependencies):
            raise ACPError("invalid database migration plan")
        if any(not isinstance(values, list) or not all(isinstance(x, str) and x for x in values)
               for values in (preconditions, postconditions, tests)):
            raise ACPError("invalid database migration checks")
        if compatibility not in {"BACKWARD_COMPATIBLE", "EXPAND_MIGRATE_CONTRACT", "BREAKING", "UNKNOWN"}:
            raise ACPError("invalid database compatibility classification")
        if case_id is not None:
            if not isinstance(case_id, str): raise ACPError("invalid case ID")
            safe_id(case_id)
        if task_id is not None:
            if not isinstance(task_id, str): raise ACPError("invalid task ID")
            safe_id(task_id)
        with self.s.guard("database-change-table"):
            existing = self.s.list("consistency/database-changes")
            if any(x["change_id"] == change_id for x in existing):
                raise ACPError("database change ID exists", 3)
            prior_ids = {x["change_id"] for x in existing}
            if any(dep not in prior_ids for dep in dependencies):
                raise ACPError("unknown database change dependency", 3)
            for prior in existing:
                if (prior["object_id"] == resource and prior["state"] not in ("APPLIED", "CANCELLED")
                        and prior["change_id"] not in dependencies):
                    raise ACPError("concurrent database changes lack explicit ordering", 3)
            state = ("WAITING_DEPENDENCY" if any(next(x for x in existing if x["change_id"] == dep)["state"] != "APPLIED"
                                                   for dep in dependencies) else "PROPOSED")
            record = {"schema_version": 1, "change_id": change_id, "object_id": resource,
                      "engine": engine.upper(), "environment": environment,
                      "instance": instance, "schema": schema, "object_type": object_type.upper(),
                      "name": name, "session_id": session_id, "principal": identity(),
                      "runtime_id": session["runtime"]["instance_id"],
                      "case_id": case_id, "task_id": task_id,
                      "proposed_change": proposed_change, "initial_state": initial_state,
                      "sequence": sequence, "preconditions": preconditions,
                      "postconditions": postconditions, "dependencies": dependencies,
                      "compatibility": compatibility, "tests": tests, "recovery": recovery,
                      "state": state, "created_at": utc(), "revision": 1}
            self.s.publish(f"consistency/database-changes/{change_id}.json", record)
        audit(self.s, session["agent_id"], "database.change.register", "ok", change_id=change_id)
        event(self.s, "DATABASE_CHANGE_REGISTERED", change_id=change_id, object_id=resource)
        return record

    def inspect(self, change_id: str) -> dict:
        return self.s.read(f"consistency/database-changes/{safe_id(change_id)}.json")

    def reserve(self, change_id: str, session_id: str, *, ttl: int = 300) -> dict:
        session = self._session(session_id)
        with self.s.guard("database-change-table"):
            latest = self.inspect(change_id)
            if latest["session_id"] != session_id or latest["runtime_id"] != session["runtime"]["instance_id"]:
                raise ACPError("database change owned by another runtime", 5)
            if latest["state"] not in ("PROPOSED", "WAITING_DEPENDENCY"):
                raise ACPError("database change cannot reserve from current state", 5)
            for dep in latest["dependencies"]:
                if self.inspect(dep)["state"] != "APPLIED":
                    raise ACPError("database migration dependency pending", 3)
            lease = LeaseManager(self.s).acquire([latest["object_id"]], session["agent_id"],
                                                 session_id=session_id, task_id=latest["task_id"], ttl=ttl)[0]
            fence = lease["holders"][session_id]["fence"]
            latest.update({"state": "RESERVED", "fence": fence, "reserved_at": utc(),
                           "revision": latest["revision"] + 1})
            self.s.replace(f"consistency/database-changes/{change_id}.json", latest)
        return latest

    def mark_applied(self, change_id: str, session_id: str, *, fence: int,
                     ledger_key: str) -> dict:
        session = self._session(session_id)
        record = self.inspect(change_id)
        if record["state"] != "RESERVED" or record["session_id"] != session_id or record["fence"] != fence:
            raise ACPError("database change not reserved by session", 5)
        LeaseManager(self.s).validate(record["object_id"], session_id, fence)
        ledger = ExternalOperations(self.s).inspect(ledger_key)
        if (ledger["state"] != "CONFIRMED" or ledger["operation"] != "database_migration"
                or ledger["target"] != record["object_id"] or ledger["session_id"] != session_id
                or ledger["task_id"] != record["task_id"] or ledger["case_id"] != record["case_id"]
                or not ledger["evidence"]):
            raise ACPError("confirmed migration evidence missing or out of scope", 5)
        with self.s.guard("database-change-table"):
            latest = self.inspect(change_id)
            if latest["state"] != "RESERVED" or latest["fence"] != fence:
                raise ACPError("database change reservation changed", 5)
            LeaseManager(self.s).validate(latest["object_id"], session_id, fence)
            latest.update({"state": "APPLIED", "ledger_operation_id": ledger["operation_id"],
                           "applied_at": utc(), "revision": latest["revision"] + 1})
            self.s.replace(f"consistency/database-changes/{change_id}.json", latest)
        audit(self.s, session["agent_id"], "database.change.applied", "ok", change_id=change_id)
        event(self.s, "DATABASE_CHANGE_APPLIED", change_id=change_id)
        try:
            LeaseManager(self.s).release(latest["object_id"], session["agent_id"], fence)
        except ACPError as exc:
            # The applied record and evidence remain authoritative. The lease
            # expires or can be reconciled; never roll back a confirmed effect.
            event(self.s, "DATABASE_CHANGE_LEASE_RELEASE_PENDING", change_id=change_id,
                  reason=str(exc))
        return latest
