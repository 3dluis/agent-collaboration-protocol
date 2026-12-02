"""Versioned guardrail manifests, coverage and fail-closed evaluation."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

from acp.core import audit, event, identity
from acp.guardrails import FAMILIES, catalog
from acp.storage import ACPError, Storage, digest, safe_id, utc

CLASSIFICATIONS = {"CORE", "MANDATORY", "CONDITIONAL", "RECOMMENDED", "ADVISORY", "CUSTOM"}
MODES = {"ENFORCE", "APPROVAL_REQUIRED", "DETECT", "WARN", "AUDIT", "COOPERATIVE"}
RESULTS = {"ALLOW", "DENY", "REQUIRE_APPROVAL", "REQUIRE_CHECKPOINT", "REQUIRE_REVIEW",
           "REQUIRE_SYNCHRONIZATION", "REQUIRE_RESOURCE_LOCK", "REQUIRE_HUMAN", "WARN",
           "NOT_APPLICABLE", "UNVERIFIABLE"}
VALIDATORS = {"GR-SEC-003": "ACP_RELATIVE_PATH", "GR-PRE-002": "SESSION_RUNTIME",
              "GR-COM-007": "MESSAGE_HASH", "GR-CAS-001": "CASE_MEMBERSHIP",
              "GR-CAS-002": "CASE_ROLE", "GR-CAS-006": "CASE_CONFLICT",
              "GR-SEC-012": "STORAGE_DOCTOR", "GR-GIT-001": "BRANCH_PIN",
              "GR-COL-009": "LEASE_FENCE"}

def manifest(item: dict) -> dict:
    identifier = item["id"]
    validator = VALIDATORS.get(identifier)
    return {"id": identifier, "name": item["name"], "description": item["description"],
            "version": item["version"], "owner": item["owner"],
            "category": item["category"], "classification": item["classification"],
            "severity": item["severity"], "status": item["status"],
            "scope": item["scope"], "events": item["events"], "conditions": [],
            "rules": item["rules"], "validator": validator,
            "required_enforcement_mode": "COOPERATIVE" if not validator else "ENFORCE",
            "effective_enforcement_mode": "COOPERATIVE" if not validator else "ENFORCE",
            "actions": item["actions"], "exception_policy": "NONE" if item["classification"] == "CORE" else "ADMIN_APPROVAL",
            "dependencies": item["dependencies"], "evaluations": item["evaluations"],
            "audit": item["audit"], "implementation_status": "IMPLEMENTED_IN_ENGINE" if validator else "DECLARED_ONLY"}

def validate(item: dict) -> None:
    required = {"id", "name", "description", "version", "owner", "category", "classification",
                "severity", "status", "scope", "events", "conditions", "rules", "validator",
                "required_enforcement_mode", "effective_enforcement_mode", "actions",
                "exception_policy", "dependencies", "evaluations", "audit", "implementation_status"}
    if not isinstance(item, dict) or required - item.keys(): raise ACPError("incomplete guardrail manifest")
    if not re.fullmatch(r"GR-[A-Z]{2,4}-[0-9]{3}", item["id"]): raise ACPError("invalid guardrail ID")
    if item["category"] not in FAMILIES or item["classification"] not in CLASSIFICATIONS:
        raise ACPError("invalid guardrail category or classification")
    if item["required_enforcement_mode"] not in MODES or item["effective_enforcement_mode"] not in MODES:
        raise ACPError("invalid enforcement mode")
    if item["validator"] and VALIDATORS.get(item["id"]) != item["validator"]:
        raise ACPError("unknown guardrail validator", 5)
    if item["classification"] == "CORE" and item["exception_policy"] != "NONE":
        raise ACPError("CORE guardrail cannot be excepted", 5)
    if not all(isinstance(item[x], list) for x in ("scope", "events", "conditions", "rules", "actions", "dependencies", "evaluations")):
        raise ACPError("invalid guardrail collection")
    if not isinstance(item["audit"], bool): raise ACPError("invalid audit flag")

def _text(item: dict) -> str:
    # JSON scalars and collections are a portable YAML 1.2 subset.
    return "# ACP guardrail manifest v1\n" + "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in item.items())

def _parse(path: Path) -> dict:
    result = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"): continue
        if ": " not in line: raise ACPError("unsupported guardrail YAML syntax")
        key, value = line.split(": ", 1)
        if key in result: raise ACPError("duplicate guardrail manifest key")
        result[key] = json.loads(value)
    validate(result)
    return result

def materialize(directory: Path, *, upgrade: bool = False) -> dict:
    if directory.is_symlink() or directory.parent.is_symlink():
        raise ACPError("symlinked guardrail directory", 5)
    directory.mkdir(parents=True, exist_ok=True)
    created = []
    existing = []
    upgraded = []
    for item in catalog():
        doc = manifest(item); validate(doc)
        path = directory / (doc["id"] + ".yaml")
        if path.is_symlink(): raise ACPError("symlinked guardrail manifest", 5)
        if path.exists():
            actual = _parse(path)
            if upgrade and doc["validator"] and actual != doc:
                previous = dict(doc)
                previous.update({"validator": None, "required_enforcement_mode": "COOPERATIVE",
                                 "effective_enforcement_mode": "COOPERATIVE",
                                 "implementation_status": "DECLARED_ONLY"})
                if actual == previous:
                    fd, name = tempfile.mkstemp(prefix=".acp-guardrail-", dir=directory)
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as handle:
                            handle.write(_text(doc)); handle.flush(); os.fsync(handle.fileno())
                        os.replace(name, path)
                    finally: Path(name).unlink(missing_ok=True)
                    upgraded.append(doc["id"])
            existing.append(doc["id"])
            continue
        fd, name = tempfile.mkstemp(prefix=".acp-guardrail-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(_text(doc)); handle.flush(); os.fsync(handle.fileno())
            try: os.link(name, path)
            except FileExistsError: existing.append(doc["id"])
            else: created.append(doc["id"])
        finally: Path(name).unlink(missing_ok=True)
    return {"created": created, "existing": existing, "upgraded": upgraded,
            "total": len(catalog())}

def coverage(directory: Path) -> dict:
    defaults = {x["id"]: x for x in catalog()}
    registered = {}
    invalid = []
    if directory.is_dir():
        for path in sorted(directory.glob("GR-*.yaml")):
            try:
                doc = _parse(path)
                if doc["id"] != path.stem or doc["id"] in registered: raise ACPError("guardrail ID collision")
                registered[doc["id"]] = doc
            except (ACPError, ValueError) as exc: invalid.append({"path": str(path), "error": str(exc)})
    matrix = []
    for identifier, item in defaults.items():
        doc = registered.get(identifier)
        validator = bool(doc and doc["validator"] and VALIDATORS.get(identifier) == doc["validator"])
        matrix.append({"id": identifier, "declared": True, "registered": bool(doc),
                       "validator_available": validator,
                       "implementation": "IMPLEMENTED_IN_ENGINE" if validator else "DECLARED_ONLY",
                       "cooperative": bool(doc and doc["effective_enforcement_mode"] == "COOPERATIVE"),
                       "preventive_in_engine": validator,
                       "provider_validated": {"CODEX": False, "CLAUDE": False, "COPILOT": False},
                       "external_enforcement_validated": False,
                       "test_evidence": []})
    return {"declared": len(defaults), "registered": len(registered),
            "validator_available": sum(x["validator_available"] for x in matrix),
            "invalid": invalid, "matrix": matrix}

def drift(directory: Path) -> dict:
    changes = []
    for item in catalog():
        expected = manifest(item)
        path = directory / (item["id"] + ".yaml")
        if not path.is_file(): changes.append({"id": item["id"], "reason": "MISSING"}); continue
        try: actual = _parse(path)
        except (ACPError, ValueError) as exc:
            changes.append({"id": item["id"], "reason": "INVALID", "detail": str(exc)}); continue
        if actual != expected:
            changes.append({"id": item["id"], "reason": "CHANGED"})
    return {"drift": changes, "count": len(changes)}

def evaluate(s: Storage, directory: Path, identifier: str, context: dict) -> dict:
    if not isinstance(context, dict): raise ACPError("evaluation context must be object")
    item = next((x for x in catalog() if x["id"] == identifier), None)
    if item is None: raise ACPError("unknown guardrail", 3)
    path = directory / (safe_id(identifier) + ".yaml")
    if not path.is_file(): raise ACPError("guardrail manifest missing", 5)
    doc = _parse(path)
    if doc["classification"] == "CORE" and doc["status"] != "ACTIVE":
        outcome, reason = "DENY", "CORE guardrail inactive"
    elif doc["status"] != "ACTIVE":
        outcome, reason = "NOT_APPLICABLE", "guardrail inactive"
    elif doc["validator"] == "ACP_RELATIVE_PATH":
        try: s.path(context["relative_path"])
        except (ACPError, KeyError, TypeError): outcome, reason = "DENY", "invalid ACP path"
        else: outcome, reason = "ALLOW", "ACP path validated"
    elif doc["validator"] == "SESSION_RUNTIME":
        try:
            session = s.read(f"sessions/{safe_id(context['session_id'])}.json")
            valid = session["principal"] == identity() and session["runtime"]["instance_id"] == context["runtime_id"]
        except (ACPError, KeyError, TypeError): valid = False
        outcome, reason = ("ALLOW", "runtime current") if valid else ("DENY", "runtime invalid")
    elif doc["validator"] == "MESSAGE_HASH":
        try:
            message = s.read(f"messages/records/{safe_id(context['message_id'])}.json")
            valid = digest({k: v for k, v in message.items() if k != "sha256"}) == message["sha256"]
        except (ACPError, KeyError, TypeError): valid = False
        outcome, reason = ("ALLOW", "message hash valid") if valid else ("DENY", "message hash invalid")
    elif doc["validator"] == "STORAGE_DOCTOR":
        try: valid = s.doctor()["safe_writes"]
        except (ACPError, OSError, KeyError): valid = False
        outcome, reason = ("ALLOW", "storage primitives verified") if valid else ("DENY", "storage unsafe")
    elif doc["validator"] == "BRANCH_PIN":
        try:
            from acp.workspace.manager import WorkspaceManager
            workspace = s.read(f"workspaces/{safe_id(context['workspace_id'])}.json")
            WorkspaceManager(s).validate(workspace["workspace_id"], workspace["session_id"])
            valid = True
        except (ACPError, KeyError, TypeError, OSError): valid = False
        outcome, reason = ("ALLOW", "workspace branch pinned") if valid else ("DENY", "workspace branch invalid")
    elif doc["validator"] == "LEASE_FENCE":
        try:
            from acp.locking.lease_manager import LeaseManager
            session = s.read(f"sessions/{safe_id(context['session_id'])}.json")
            valid = session["principal"] == identity()
            if valid:
                LeaseManager(s).validate(context["resource"], context["session_id"], context["fence"])
        except (ACPError, KeyError, TypeError, ValueError): valid = False
        outcome, reason = ("ALLOW", "lease fence current") if valid else ("DENY", "lease fence invalid")
    elif doc["validator"] in ("CASE_MEMBERSHIP", "CASE_ROLE", "CASE_CONFLICT"):
        try:
            from acp.development_cases.manager import Cases
            cases = Cases(s)
            case = cases.require_member(context["case_id"])
            if doc["validator"] == "CASE_MEMBERSHIP":
                valid = True
            elif doc["validator"] == "CASE_ROLE":
                session = s.read(f"sessions/{safe_id(context['session_id'])}.json")
                valid = (session["principal"] == identity()
                         and session["role"] in case["members"][identity()]["roles"]
                         and session["project"] == case["project"])
            else:
                valid = not cases.conflicts(case["case_id"])
        except (ACPError, KeyError, TypeError): valid = False
        outcome, reason = ("ALLOW", "case control passed") if valid else ("DENY", "case control failed")
    else:
        outcome, reason = "UNVERIFIABLE", "no deterministic validator registered"
    if outcome not in RESULTS: raise ACPError("invalid guardrail result")
    result = {"evaluation_id": str(uuid.uuid4()), "guardrail_id": identifier,
              "version": doc["version"], "principal": identity(), "at": utc(),
              "context_hash": digest(context), "result": outcome, "reason": reason,
              "validator": doc["validator"], "manifest_hash": digest(doc)}
    s.publish(f"guardrails/evaluations/{result['evaluation_id']}.json", result)
    event(s, "GUARDRAIL_EVALUATED", guardrail_id=identifier, result=outcome)
    if outcome == "DENY": event(s, "GUARDRAIL_DENIED", guardrail_id=identifier)
    audit(s, identity(), "guardrail.evaluate", outcome.lower(), guardrail_id=identifier)
    return result

def request_exception(s: Storage, directory: Path, identifier: str, session_id: str,
                      operation: str, resource: str, reason: str) -> dict:
    doc = _parse(directory / (safe_id(identifier) + ".yaml"))
    if doc["exception_policy"] == "NONE" or doc["classification"] == "CORE":
        raise ACPError("guardrail is not exceptable", 5)
    session = s.read(f"sessions/{safe_id(session_id)}.json")
    if session["principal"] != identity(): raise ACPError("session identity mismatch", 5)
    if not reason.strip(): raise ACPError("exception justification required")
    rid = str(uuid.uuid4())
    request = {"request_id": rid, "guardrail_id": identifier, "session_id": session_id,
               "principal": identity(), "operation": operation, "resource": resource,
               "justification": reason, "state": "PENDING_APPROVAL", "created_at": utc(),
               "approval_required": True}
    s.publish(f"guardrails/exceptions/{rid}.json", request)
    event(s, "GUARDRAIL_EXCEPTION_REQUESTED", guardrail_id=identifier, request_id=rid)
    return request
