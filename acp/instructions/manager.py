"""Instruction lifecycle, routing and effective references; no command execution."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from acp.core import audit, event, identity, own_agent
from acp.storage import ACPError, Storage, digest, safe_id, utc

TYPES = set("GENERAL_INSTRUCTION TECHNICAL_INSTRUCTION ARCHITECTURAL_INSTRUCTION IMPLEMENTATION_INSTRUCTION QA_INSTRUCTION SECURITY_INSTRUCTION GOVERNANCE_INSTRUCTION DOCUMENTATION_INSTRUCTION GIT_INSTRUCTION RESOURCE_INSTRUCTION COORDINATION_INSTRUCTION PRIORITY_INSTRUCTION CORRECTION_INSTRUCTION CONSTRAINT_INSTRUCTION STOP_REQUEST PAUSE_REQUEST RESUME_REQUEST REVIEW_REQUEST EMERGENCY_DIRECTIVE PROJECT_DIRECTIVE".split())
MODES = {"ADVISORY", "REQUESTED", "MANDATORY", "CONDITIONAL", "APPROVAL_REQUIRED", "EMERGENCY"}
VALIDITY = {"ONE_TIME", "SESSION", "TASK", "PLAN", "SPRINT", "PROJECT", "TIME_BOUND", "UNTIL_REVOKED"}
ACKS = {"RECEIVED", "ACKNOWLEDGED", "UNDER_REVIEW", "ACCEPTED", "REJECTED", "APPLIED", "NOT_APPLICABLE"}

def _key(value: str) -> str: return hashlib.sha256(value.encode()).hexdigest()

def _date(value: str | None) -> datetime | None:
    if value is None: return None
    try: return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc: raise ACPError("invalid instruction timestamp") from exc

def _config() -> tuple[dict, Path]:
    explicit = os.getenv("ACP_INSTRUCTION_POLICY")
    path = Path(explicit) if explicit else Path.cwd() / "config/acp/instructions.json"
    if explicit and (not path.is_absolute() or path.is_symlink()):
        raise ACPError("instruction policy must be absolute and not symlinked", 5)
    if not path.is_file(): path = Path(__file__).resolve().parents[2] / "config/acp/instructions.json"
    doc = json.loads(path.read_text())
    if doc.get("version") != 1 or not isinstance(doc.get("instruction_management"), dict):
        raise ACPError("invalid instruction policy", 5)
    return doc["instruction_management"], path

def _trusted(path: Path) -> bool:
    from acp.security.trusted_policy import administrator_owned
    return bool(os.getenv("ACP_INSTRUCTION_POLICY")) and administrator_owned(path)

class Instructions:
    def __init__(self, s: Storage): self.s = s

    def _read(self, instruction_id: str) -> tuple[dict, dict]:
        iid = safe_id(instruction_id)
        doc = self.s.read(f"instructions/registry/{iid}.json")
        if digest({k: v for k, v in doc.items() if k != "integrity_hash"}) != doc["integrity_hash"]:
            raise ACPError("instruction integrity violation", 4)
        state = self.s.read(f"instructions/status/{iid}.json")
        return doc, state

    def _sender(self, agent_id: str) -> tuple[dict, dict]:
        agent = own_agent(self.s, agent_id)
        session = self.s.read(f"sessions/{safe_id(agent['session_id'])}.json")
        if session["principal"] != identity() or session["status"] in ("OFFLINE", "STALE", "TERMINATED"):
            raise ACPError("issuer session inactive", 5)
        return agent, session

    def create(self, sender: str, recipients: list[dict], instruction_type: str,
               mode: str, subject: str, description: str, *, payload: dict | None = None,
               scope: str = "", validity: str = "UNTIL_REVOKED", effective_from: str | None = None,
               expires_at: str | None = None, task_ids: list[str] | None = None,
               evidence_required: bool = False) -> dict:
        agent, session = self._sender(sender)
        config, path = _config()
        if not config.get("enabled", False): raise ACPError("instruction management disabled", 5)
        if instruction_type not in TYPES or mode not in MODES or validity not in VALIDITY:
            raise ACPError("invalid instruction type, mode or validity")
        if not subject.strip() or not description.strip() or not isinstance(payload or {}, dict):
            raise ACPError("instruction content required")
        if mode not in ("ADVISORY", "REQUESTED"):
            raise ACPError("directive requires formal authority and approval", 5)
        if not recipients: raise ACPError("instruction recipient required")
        normalized = []
        for item in recipients:
            if not isinstance(item, dict) or item.get("type") not in ("USER", "SESSION"):
                raise ACPError("unsupported recipient selector", 5)
            value = item.get("value")
            if not isinstance(value, str) or not value or len(value) > 256:
                raise ACPError("invalid recipient")
            principal = value
            if item["type"] == "SESSION":
                principal = self.s.read(f"sessions/{safe_id(value)}.json")["principal"]
            if principal != identity():
                cross = config.get("cross_user", {})
                if not cross.get("enabled", False) or not _trusted(path):
                    raise ACPError("cross-user instruction requires trusted administrator policy", 5)
                if not any(g.get("sender") == identity() and g.get("recipient") == principal
                           and g.get("scope") == scope and session["role"] in g.get("roles", [])
                           for g in cross.get("grants", [])):
                    raise ACPError("instruction authority missing", 5)
            normalized.append({"type": item["type"], "value": value})
        begin, expiry = _date(effective_from), _date(expires_at)
        if begin and begin.tzinfo is None or expiry and expiry.tzinfo is None:
            raise ACPError("timestamps must include timezone")
        if validity == "TIME_BOUND" and not expiry: raise ACPError("time-bound instruction needs expiry")
        if expiry and expiry <= datetime.now(timezone.utc): raise ACPError("instruction already expired")
        if begin and expiry and begin >= expiry: raise ACPError("invalid instruction window")
        for task_id in task_ids or []: self.s.read(f"tasks/registry/{safe_id(task_id)}.json")
        iid = str(uuid.uuid4())
        doc = {"protocol_version": "1.0", "instruction_id": iid,
               "correlation_id": iid, "conversation_id": iid,
               "instruction_type": instruction_type, "instruction_mode": mode,
               "sender": sender, "sender_principal": identity(), "sender_session": session["session_id"],
               "sender_role": session["role"], "recipients": normalized, "subject": subject,
               "description": description, "structured_payload": payload or {}, "scope": scope,
               "priority": "P3", "justification": "", "authority": "SENDER_ONLY",
               "applicable_tasks": task_ids or [], "applicable_resources": [], "constraints": [],
               "expected_behavior": "", "expected_result": "", "acknowledgment_required": True,
               "compliance_evidence_required": evidence_required, "effective_from": effective_from,
               "expires_at": expires_at, "validity": validity, "supersedes": None,
               "policy_references": [], "created_at": utc()}
        doc["integrity_hash"] = digest(doc)
        if len(json.dumps(doc).encode()) > 65536: raise ACPError("instruction exceeds 64 KiB")
        self.s.publish(f"instructions/registry/{iid}.json", doc)
        self.s.publish(f"instructions/status/{iid}.json",
                       {"instruction_id": iid, "status": "DRAFT", "revision": 0})
        event(self.s, "INSTRUCTION_CREATED", instruction_id=iid, session_id=session["session_id"])
        audit(self.s, sender, "instruction.create", "ok", instruction_id=iid)
        return doc

    def send(self, instruction_id: str, sender: str) -> dict:
        agent, session = self._sender(sender)
        doc, state = self._read(instruction_id)
        if doc["sender"] != sender or doc["sender_session"] != session["session_id"]:
            raise ACPError("not instruction issuer", 5)
        if state["status"] not in ("DRAFT", "ISSUED", "CONFLICTED"):
            raise ACPError("instruction not issuable", 3)
        conflicts = self._conflicts(doc)
        target = "CONFLICTED" if conflicts else "ISSUED"
        if state["status"] == "DRAFT":
            self.s.mutate(f"instructions/status/{safe_id(instruction_id)}.json",
                          lambda x: {**x, "status": target, "issued_at": utc(), "conflicts": conflicts})
            event(self.s, "INSTRUCTION_CONFLICTED" if conflicts else "INSTRUCTION_ISSUED",
                  instruction_id=instruction_id, session_id=session["session_id"])
        self._route(doc)
        audit(self.s, sender, "instruction.send", target.lower(), instruction_id=instruction_id)
        return {"instruction_id": instruction_id, "status": target, "conflicts": conflicts}

    def _conflicts(self, doc: dict) -> list[str]:
        required = set(doc["structured_payload"].get("required_actions", []))
        forbidden = set(doc["structured_payload"].get("forbidden_actions", []))
        if required & forbidden: return [doc["instruction_id"]]
        result = []
        for other in self.s.list("instructions/registry"):
            if other["instruction_id"] == doc["instruction_id"] or other["recipients"] != doc["recipients"]:
                continue
            try: _, state = self._read(other["instruction_id"])
            except ACPError: continue
            if state["status"] != "ISSUED" or other.get("scope") != doc.get("scope"): continue
            other_required = set(other["structured_payload"].get("required_actions", []))
            other_forbidden = set(other["structured_payload"].get("forbidden_actions", []))
            if required & other_forbidden or forbidden & other_required:
                result.append(other["instruction_id"])
        return result

    def _route(self, doc: dict) -> None:
        for recipient in doc["recipients"]:
            path = (f"instructions/inbox/{recipient['type'].lower()}s/"
                    f"{_key(recipient['value'])}/{doc['instruction_id']}.json")
            try: self.s.publish(path, {"instruction_id": doc["instruction_id"]})
            except ACPError as exc:
                if exc.code != 3: raise

    def reconcile(self) -> dict:
        repaired = expired = 0
        for doc in self.s.list("instructions/registry"):
            try: canonical, state = self._read(doc["instruction_id"])
            except ACPError: continue
            if state["status"] in ("ISSUED", "CONFLICTED"):
                for recipient in canonical["recipients"]:
                    path = (f"instructions/inbox/{recipient['type'].lower()}s/"
                            f"{_key(recipient['value'])}/{canonical['instruction_id']}.json")
                    try: self.s.read(path)
                    except ACPError as exc:
                        if exc.code != 3: raise
                        self._route(canonical); repaired += 1
                expiry = _date(canonical["expires_at"])
                if expiry and expiry <= datetime.now(timezone.utc):
                    self.s.mutate(f"instructions/status/{canonical['instruction_id']}.json",
                                  lambda x: {**x, "status": "EXPIRED", "expired_at": utc()})
                    event(self.s, "INSTRUCTION_EXPIRED", instruction_id=canonical["instruction_id"])
                    expired += 1
        return {"repaired_instruction_routes": repaired, "expired_instructions": expired}

    def inbox(self, session_id: str) -> list[dict]:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity(): raise ACPError("instruction inbox denied", 5)
        paths = (f"instructions/inbox/users/{_key(identity())}",
                 f"instructions/inbox/sessions/{_key(session_id)}")
        ids = {x["instruction_id"] for path in paths for x in self.s.list(path)}
        result = []
        for iid in sorted(ids):
            doc, state = self._read(iid)
            if state["status"] not in ("ISSUED", "CONFLICTED"): continue
            if (expiry := _date(doc["expires_at"])) and expiry <= datetime.now(timezone.utc): continue
            result.append({"instruction_id": iid, "status": state["status"],
                           "subject": doc["subject"], "mode": doc["instruction_mode"],
                           "integrity_hash": doc["integrity_hash"]})
        return result

    def effective(self, session_id: str) -> list[dict]:
        items = self.inbox(session_id)
        return [x for x in items if x["status"] == "ISSUED"]

    def acknowledge(self, instruction_id: str, session_id: str, stage: str,
                    evidence: str | None = None) -> dict:
        if stage not in ACKS: raise ACPError("invalid instruction acknowledgment")
        if instruction_id not in {x["instruction_id"] for x in self.inbox(session_id)}:
            raise ACPError("instruction not addressed or inactive", 5)
        doc, state = self._read(instruction_id)
        if state["status"] == "CONFLICTED" and stage in ("ACCEPTED", "APPLIED"):
            raise ACPError("conflicted instruction cannot be applied", 5)
        if stage == "APPLIED" and doc["compliance_evidence_required"] and not evidence:
            raise ACPError("compliance evidence required", 5)
        path = f"instructions/acknowledgments/{safe_id(instruction_id)}-{safe_id(session_id)}.json"
        result = self.s.mutate(path, lambda x: {**x, "stage": stage, "evidence": evidence,
                                                "at": utc()}, create={"instruction_id": instruction_id,
                                                                      "session_id": session_id})
        event(self.s, "INSTRUCTION_ACKNOWLEDGED" if stage != "APPLIED" else "INSTRUCTION_APPLIED",
              instruction_id=instruction_id, session_id=session_id)
        return result

    def revoke(self, instruction_id: str, sender: str, reason: str) -> dict:
        self._sender(sender)
        doc, state = self._read(instruction_id)
        if doc["sender"] != sender or doc["sender_principal"] != identity():
            raise ACPError("not instruction issuer", 5)
        if not reason.strip(): raise ACPError("revocation reason required")
        if state["status"] in ("REVOKED", "EXPIRED"): raise ACPError("instruction inactive", 3)
        result = self.s.mutate(f"instructions/status/{safe_id(instruction_id)}.json",
                               lambda x: {**x, "status": "REVOKED", "revoked_at": utc(),
                                          "reason": reason})
        self.s.publish(f"instructions/revocations/{safe_id(instruction_id)}.json",
                       {"instruction_id": instruction_id, "reason": reason, "at": utc(),
                        "principal": identity()})
        event(self.s, "INSTRUCTION_REVOKED", instruction_id=instruction_id)
        audit(self.s, sender, "instruction.revoke", "ok", instruction_id=instruction_id)
        return result
