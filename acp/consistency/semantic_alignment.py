"""Immutable functional interpretations and conservative disagreement detection.

This compares explicit structured claims. It cannot decide whether two prose
descriptions are semantically equivalent; every difference is a review candidate.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid

from acp.core import audit, event, identity
from acp.storage import ACPError, Storage, safe_id, utc

SHA256 = re.compile(r"^[0-9a-f]{64}$")
FIELDS = {"requirements", "actors", "behaviors", "assumptions", "constraints",
          "acceptance_criteria", "questions", "dependencies", "decisions"}
MATERIAL = {"requirements", "actors", "behaviors", "constraints",
            "acceptance_criteria", "dependencies", "decisions"}


def _claims(document: dict) -> dict[str, list[str]]:
    if not isinstance(document, dict) or set(document) != FIELDS:
        raise ACPError("invalid semantic interpretation contract")
    result = {}
    for field in FIELDS:
        values = document[field]
        if (not isinstance(values, list) or len(values) > 100
                or any(not isinstance(v, str) or not v.strip() or len(v) > 2000 for v in values)):
            raise ACPError("invalid semantic interpretation claims")
        result[field] = sorted(set(v.strip() for v in values))
    if not result["requirements"] or not result["behaviors"] or not result["acceptance_criteria"]:
        raise ACPError("requirements, behaviors and acceptance criteria required")
    return result


class SemanticAlignment:
    def __init__(self, storage: Storage): self.s = storage

    def _session(self, session_id: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if (session["principal"] != identity() or session["status"] in
                ("STALE", "OFFLINE", "DISCONNECTED", "TERMINATED", "QUARANTINED")):
            raise ACPError("interpretation session invalid", 5)
        return session

    def submit(self, session_id: str, scope_id: str, requirements_sha256: str,
               claims: dict, *, case_id: str | None = None) -> dict:
        session = self._session(session_id)
        scope_id = safe_id(scope_id)
        if not isinstance(requirements_sha256, str) or not SHA256.fullmatch(requirements_sha256):
            raise ACPError("verified requirements SHA-256 required")
        if case_id:
            from acp.development_cases.manager import Cases
            case = Cases(self.s).require_member(safe_id(case_id), role=session["role"])
            if case["project"] != session["project"]:
                raise ACPError("interpretation case project mismatch", 5)
        normalized = _claims(claims)
        record = {"apiVersion": "acp.cirp/v1", "kind": "SemanticInterpretation",
                  "interpretation_id": str(uuid.uuid4()), "scope_id": scope_id,
                  "case_id": case_id, "project": session["project"],
                  "requirements_sha256": requirements_sha256,
                  "principal": session["principal"], "session_id": session_id,
                  "claims": normalized, "created_at": utc()}
        record["integrity_sha256"] = hashlib.sha256(json.dumps(record, sort_keys=True,
            separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        self.s.publish(f"consistency/interpretations/{record['interpretation_id']}.json", record)
        audit(self.s, session["agent_id"], "semantic.interpretation.submit", "ok",
              scope_id=scope_id, interpretation_id=record["interpretation_id"])
        event(self.s, "SEMANTIC_INTERPRETATION_SUBMITTED", scope_id=scope_id,
              interpretation_id=record["interpretation_id"])
        return record

    def _records(self, session_id: str, scope_id: str, case_id: str | None) -> list[dict]:
        session = self._session(session_id)
        if case_id:
            from acp.development_cases.manager import Cases
            case = Cases(self.s).require_member(safe_id(case_id), role=session["role"])
            if case["project"] != session["project"]:
                raise ACPError("interpretation case project mismatch", 5)
        records = []
        for item in self.s.list("consistency/interpretations"):
            if (item.get("scope_id") != safe_id(scope_id) or item.get("case_id") != case_id
                    or item.get("project") != session["project"]):
                continue
            raw = {k: v for k, v in item.items() if k != "integrity_sha256"}
            digest = hashlib.sha256(json.dumps(raw, sort_keys=True, separators=(",", ":"),
                                         ensure_ascii=False).encode()).hexdigest()
            if digest != item.get("integrity_sha256"):
                raise ACPError("interpretation integrity changed", 5)
            records.append(item)
        return records

    def compare(self, session_id: str, scope_id: str, *, case_id: str | None = None) -> dict:
        records = self._records(session_id, scope_id, case_id)
        latest = {}
        for item in records:
            key = item["session_id"]
            if key not in latest or (item["created_at"], item["interpretation_id"]) > (
                    latest[key]["created_at"], latest[key]["interpretation_id"]):
                latest[key] = item
        selected = sorted(latest.values(), key=lambda x: x["interpretation_id"])
        differences = []
        for i, left in enumerate(selected):
            for right in selected[i + 1:]:
                fields = [field for field in sorted(FIELDS)
                          if left["claims"][field] != right["claims"][field]]
                if left["requirements_sha256"] != right["requirements_sha256"]:
                    fields.insert(0, "requirements_sha256")
                if fields:
                    differences.append({"left": left["interpretation_id"],
                                        "right": right["interpretation_id"],
                                        "fields": fields,
                                        "material_candidate": bool(set(fields) & MATERIAL)
                                        or "requirements_sha256" in fields})
        return {"scope_id": safe_id(scope_id), "case_id": case_id,
                "interpretations": [x["interpretation_id"] for x in selected],
                "differences": differences,
                "status": "REVIEW_REQUIRED" if differences else "ALIGNED_STRUCTURALLY",
                "limitation": "Textual equality does not prove semantic agreement; differences require authorized review."}

    def reconcile(self, session_id: str, scope_id: str, *, case_id: str | None = None) -> dict:
        session = self._session(session_id)
        result = self.compare(session_id, scope_id, case_id=case_id)
        if not result["differences"]: return result
        fingerprint = hashlib.sha256(json.dumps({
            "project": session["project"], "scope": scope_id, "case": case_id,
            "interpretations": result["interpretations"]}, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
        record = {"conflict_id": fingerprint, "project": session["project"],
                  "scope_id": safe_id(scope_id), "case_id": case_id,
                  "interpretations": result["interpretations"],
                  "differences": result["differences"], "state": "REVIEW_REQUIRED",
                  "created_at": utc(), "detected_by": session_id}
        path = f"consistency/semantic-conflicts/{fingerprint}.json"
        with self.s.guard("semantic-conflicts"):
            try: self.s.publish(path, record)
            except ACPError as exc:
                if exc.code != 3: raise
            else:
                event(self.s, "SEMANTIC_ALIGNMENT_CONFLICT", scope_id=scope_id,
                      conflict_id=fingerprint, case_id=case_id)
                audit(self.s, session["agent_id"], "semantic.alignment.conflict", "review_required",
                      scope_id=scope_id, conflict_id=fingerprint)
        return {**result, "conflict_id": fingerprint}
