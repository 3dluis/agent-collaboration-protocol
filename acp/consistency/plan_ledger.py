"""Execution ledger for approved case plans; task claims are never verification."""
from __future__ import annotations

import json
from pathlib import Path

from acp.core import audit, event, identity
from acp.development_cases.manager import Cases
from acp.storage import ACPError, Storage, safe_id, utc


class PlanLedger:
    def __init__(self, s: Storage): self.s = s

    def _session(self, session_id: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in (
                "STALE", "OFFLINE", "DISCONNECTED", "TERMINATED", "QUARANTINED"):
            raise ACPError("plan ledger session invalid", 5)
        return session

    def _case(self, case_id: str, session: dict) -> dict:
        case = Cases(self.s).require_member(case_id, role=session["role"])
        if (case["project"] != session["project"] or not Cases(self.s).approval_valid(case)):
            raise ACPError("case plan approval is not valid", 5)
        return case

    @staticmethod
    def _steps(steps: list[dict]) -> dict[str, dict]:
        if not isinstance(steps, list) or not steps: raise ACPError("plan steps required")
        indexed = {}
        fields = {"id", "phase", "description", "task_id", "dependencies", "acceptance", "deliverables"}
        for step in steps:
            if not isinstance(step, dict) or set(step) != fields:
                raise ACPError("invalid plan step contract")
            sid = safe_id(step["id"])
            if sid in indexed: raise ACPError("duplicate plan step", 3)
            if any(not isinstance(step[k], str) or not step[k].strip()
                   for k in ("phase", "description", "task_id", "acceptance")):
                raise ACPError("incomplete plan step")
            safe_id(step["task_id"])
            if (not isinstance(step["dependencies"], list)
                    or not isinstance(step["deliverables"], list)
                    or not step["deliverables"]
                    or any(not isinstance(x, str) or not x.strip() for x in step["deliverables"])
                    or any(not isinstance(x, str) or not x.strip() for x in step["dependencies"])):
                raise ACPError("invalid plan step dependencies or deliverables")
            for dependency in step["dependencies"]: safe_id(dependency)
            indexed[sid] = {**step, "state": "PENDING", "evidence": [], "updated_at": utc()}
        if any(dep not in indexed or dep == sid for sid, step in indexed.items()
               for dep in step["dependencies"]):
            raise ACPError("unknown or self-referential plan step dependency", 3)
        visited, visiting = set(), set()
        def visit(node: str):
            if node in visiting: raise ACPError("cyclic plan steps", 3)
            if node in visited: return
            visiting.add(node)
            for dep in indexed[node]["dependencies"]: visit(dep)
            visiting.remove(node); visited.add(node)
        for node in indexed: visit(node)
        return indexed

    def register(self, case_id: str, session_id: str, steps: list[dict]) -> dict:
        session = self._session(session_id)
        case = self._case(case_id, session)
        if case["coordinator_principal"] != identity():
            raise ACPError("only case coordinator may register execution plan", 5)
        indexed = self._steps(steps)
        for step in indexed.values():
            task = self.s.read(f"tasks/registry/{step['task_id']}.json")
            if task.get("case_id") != case_id or task.get("project") != case["project"]:
                raise ACPError("plan step task outside approved case", 5)
        artifact = self.s.read(f"artifacts/registry/{safe_id(case['plan_ref'])}.json")
        if artifact["artifact_type"] not in {"IMPLEMENTATION_PLAN", "DEVELOPMENT_PLAN"}:
            raise ACPError("approved artifact is not an implementation plan", 5)
        # Bind ledger steps to a reviewed, hashed plan file. Free-form plan
        # prose cannot be converted into executable obligations safely.
        plan_files = []
        for item in artifact["manifest"]["files"]:
            path = Path(artifact["root"]) / item["path"]
            if path.suffix != ".json": continue
            try: document = json.loads(path.read_text())
            except (OSError, ValueError): continue
            if (isinstance(document, dict) and document.get("apiVersion") == "acp.cirp/v1"
                    and document.get("kind") == "ImplementationPlan"):
                plan_files.append(document)
        if len(plan_files) != 1 or plan_files[0].get("steps") != steps:
            raise ACPError("plan steps differ from approved artifact", 5)
        record = {"schema_version": 1, "case_id": case_id, "plan_artifact_id": case["plan_ref"],
                  "plan_sha256": artifact["sha256"], "plan_version": artifact["version"],
                  "scope_hash": case["scope_hash"], "openspec_ref": case.get("openspec_ref"),
                  "steps": indexed, "created_by": session_id, "created_at": utc(), "revision": 1}
        with self.s.guard("plan-execution-ledgers"):
            self.s.publish(f"consistency/plan-ledgers/{safe_id(case_id)}.json", record)
        audit(self.s, session["agent_id"], "plan.ledger.register", "ok", case_id=case_id)
        return record

    def inspect(self, case_id: str) -> dict:
        return self.s.read(f"consistency/plan-ledgers/{safe_id(case_id)}.json")

    def _current(self, case_id: str, session: dict) -> dict:
        case = self._case(case_id, session)
        record = self.inspect(case_id)
        artifact = self.s.read(f"artifacts/registry/{safe_id(record['plan_artifact_id'])}.json")
        if (record["scope_hash"] != case["scope_hash"] or record["plan_artifact_id"] != case["plan_ref"]
                or record["plan_sha256"] != artifact["sha256"]
                or record["plan_version"] != artifact["version"]
                or record["openspec_ref"] != case.get("openspec_ref")):
            raise ACPError("approved plan or case context changed", 5)
        return record

    def mark_implemented(self, case_id: str, step_id: str, session_id: str) -> dict:
        session = self._session(session_id)
        self._current(case_id, session)
        step_id = safe_id(step_id)
        def change(record):
            self._current(case_id, session)
            step = record["steps"].get(step_id)
            if not step: raise ACPError("unknown plan step", 3)
            if step["state"] != "PENDING": raise ACPError("plan step already advanced", 3)
            if any(record["steps"][dep]["state"] != "VERIFIED" for dep in step["dependencies"]):
                raise ACPError("plan step dependency not verified", 3)
            task = self.s.read(f"tasks/registry/{step['task_id']}.json")
            if task.get("owner_session") != session_id or task["state"] not in (
                    "UNDER_REVIEW", "READY_FOR_QA", "TESTING", "COMPLETED", "VERIFIED", "CLOSED"):
                raise ACPError("task not submitted by its executor", 5)
            results = task.get("results", [])
            if not results or not results[-1].get("declared", {}).get("evidence") or \
                    not results[-1].get("declared", {}).get("deliverables"):
                raise ACPError("task result lacks declared evidence", 5)
            step["state"] = "IMPLEMENTED"
            step["evidence"] = [{"task_id": step["task_id"], "task_revision": task["revision"],
                                 "result_index": len(results) - 1, "kind": "DECLARED"}]
            step["updated_at"] = utc()
            return record
        updated = self.s.mutate(f"consistency/plan-ledgers/{safe_id(case_id)}.json", change)
        event(self.s, "PLAN_STEP_IMPLEMENTED", case_id=case_id, step_id=step_id)
        return updated

    def verify(self, case_id: str, step_id: str, session_id: str) -> dict:
        session = self._session(session_id)
        self._current(case_id, session)
        step_id = safe_id(step_id)
        def change(record):
            self._current(case_id, session)
            step = record["steps"].get(step_id)
            if not step or step["state"] != "IMPLEMENTED":
                raise ACPError("plan step has not been implemented", 3)
            task = self.s.read(f"tasks/registry/{step['task_id']}.json")
            evidence = step["evidence"][0]
            result = task["results"][evidence["result_index"]]
            executor = self.s.read(f"sessions/{safe_id(task['owner_session'])}.json")
            if (session["principal"] == executor["principal"] or task["state"] not in ("VERIFIED", "CLOSED")
                    or not result.get("verified") or not result.get("declared", {}).get("evidence")
                    or task["revision"] < evidence["task_revision"]):
                raise ACPError("independent verified task evidence required", 5)
            step["state"] = "VERIFIED"; step["verified_by"] = session_id
            step["verified_at"] = utc(); step["updated_at"] = utc()
            return record
        updated = self.s.mutate(f"consistency/plan-ledgers/{safe_id(case_id)}.json", change)
        audit(self.s, session["agent_id"], "plan.step.verify", "ok", case_id=case_id, step_id=step_id)
        return updated

    def status(self, case_id: str, session_id: str) -> dict:
        session = self._session(session_id)
        record = self._current(case_id, session)
        steps = {}
        for sid, item in record["steps"].items():
            state = item["state"]
            if state == "VERIFIED":
                task = self.s.read(f"tasks/registry/{safe_id(item['task_id'])}.json")
                evidence = item["evidence"][0]
                if (task["state"] not in ("VERIFIED", "CLOSED") or
                        not task["results"][evidence["result_index"]].get("verified")):
                    state = "INVALIDATED"
            steps[sid] = state
        return {"case_id": case_id, "plan_sha256": record["plan_sha256"],
                "steps": steps, "complete": bool(steps) and all(x == "VERIFIED" for x in steps.values()),
                "pending": [sid for sid, state in steps.items() if state != "VERIFIED"]}
