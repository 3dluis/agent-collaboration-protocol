"""Persistent cross-user task assignment with explicit authority and acceptance."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from acp.core import audit, event, identity, own_agent
from acp.presence.service import Presence
from acp.storage import ACPError, Storage, safe_id, utc

MODES = {"DIRECT_SESSION", "USER_ASSIGNMENT", "ROLE_ASSIGNMENT", "TEAM_ASSIGNMENT",
         "CAPABILITY_ASSIGNMENT", "COMPETING_CONSUMERS", "PARALLEL_ASSIGNMENT",
         "COLLABORATIVE_ASSIGNMENT", "INDEPENDENT_REVIEW"}
RISK = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
TRANSITIONS = {
    "DRAFT": {"PENDING_ACCEPTANCE", "CANCELLED"},
    "PENDING_ACCEPTANCE": {"ACCEPTED", "REJECTED", "CANCELLED"},
    "ACCEPTED": {"READY", "WAITING_DEPENDENCY", "IN_PROGRESS", "CANCELLED"},
    "READY": {"IN_PROGRESS", "WAITING_DEPENDENCY", "CANCELLED"},
    "WAITING_DEPENDENCY": {"READY", "CANCELLED"},
    "IN_PROGRESS": {"BLOCKED", "WAITING_DECISION", "WAITING_APPROVAL", "PAUSED",
                    "UNDER_REVIEW", "RECOVERY_REQUIRED", "CANCELLED"},
    "BLOCKED": {"IN_PROGRESS", "PAUSED", "CANCELLED"},
    "WAITING_DECISION": {"IN_PROGRESS", "CANCELLED"},
    "WAITING_APPROVAL": {"IN_PROGRESS", "CANCELLED"},
    "PAUSED": {"IN_PROGRESS", "RECOVERY_REQUIRED", "CANCELLED"},
    "UNDER_REVIEW": {"CORRECTION_REQUIRED", "READY_FOR_QA", "COMPLETED", "CANCELLED"},
    "CORRECTION_REQUIRED": {"IN_PROGRESS", "CANCELLED"},
    "READY_FOR_QA": {"TESTING", "CANCELLED"},
    "TESTING": {"CORRECTION_REQUIRED", "COMPLETED", "CANCELLED"},
    "COMPLETED": {"VERIFIED", "CORRECTION_REQUIRED"},
    "VERIFIED": {"CLOSED", "CORRECTION_REQUIRED"},
    "RECOVERY_REQUIRED": {"IN_PROGRESS", "REASSIGNMENT_PENDING", "CANCELLED"},
    "REASSIGNMENT_PENDING": {"PENDING_ACCEPTANCE", "CANCELLED"},
    "REJECTED": set(), "CLOSED": set(), "CANCELLED": set(),
}

def _key(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()

def _config() -> tuple[dict, Path]:
    explicit = os.getenv("ACP_TASK_ASSIGNMENT_POLICY")
    path = Path(explicit) if explicit else Path.cwd() / "config/acp/task-assignment.json"
    if explicit and (not path.is_absolute() or path.is_symlink()):
        raise ACPError("task policy path must be absolute and not symlinked", 5)
    if not path.is_file():
        path = Path(__file__).resolve().parents[2] / "config/acp/task-assignment.json"
    doc = json.loads(path.read_text())
    if doc.get("version") != 1 or not isinstance(doc.get("task_assignment"), dict):
        raise ACPError("invalid task assignment policy", 5)
    return doc["task_assignment"], path

def _trusted_cross_user(path: Path) -> bool:
    """Unix policy must be admin-owned and not writable by the agent UID/group."""
    from acp.security.trusted_policy import administrator_owned
    return bool(os.getenv("ACP_TASK_ASSIGNMENT_POLICY")) and administrator_owned(path)

class TaskAssignments:
    def __init__(self, s: Storage): self.s = s

    def _task(self, task_id: str) -> dict:
        return self.s.read(f"tasks/registry/{safe_id(task_id)}.json")

    def _actor(self, agent_id: str) -> tuple[dict, dict]:
        agent = own_agent(self.s, agent_id)
        session = self.s.read(f"sessions/{safe_id(agent['session_id'])}.json")
        if (session["principal"] != identity() or session["status"] in
                ("STALE", "OFFLINE", "TERMINATED", "QUARANTINED")):
            raise ACPError("assigner session inactive", 5)
        return agent, session

    def create(self, actor_id: str, title: str, *, description: str = "", objective: str = "",
               project: str = "", acceptance: str = "", dependencies: list[str] | None = None,
               required_role: str | None = None, capabilities: list[str] | None = None,
               resources: list[str] | None = None, risk: str = "LOW", priority: int = 5,
               parent_id: str | None = None, case_id: str | None = None) -> dict:
        actor, session = self._actor(actor_id)
        case_id = case_id or session.get("active_case_id")
        if case_id:
            from acp.development_cases.manager import Cases
            case = Cases(self.s).require_member(case_id, role=session["role"])
            if case["project"] != session["project"] or session.get("active_case_id") != case_id:
                raise ACPError("task case is not active in assigner session", 5)
        if not title.strip() or not acceptance.strip(): raise ACPError("title and acceptance criteria required")
        if project and project != session["project"]:
            raise ACPError("task project differs from assigner session", 5)
        if risk not in RISK or not 0 <= priority <= 9: raise ACPError("invalid risk or priority")
        from acp.locking.resource_resolver import canonical
        normalized_resources = sorted({canonical(x if ":" in x else "file:" + x)
                                       for x in (resources or [])})
        if case_id:
            from acp.locking.hierarchy import covers
            if any(not any(covers(scope, item) for scope in case["resources"])
                   for item in normalized_resources):
                raise ACPError("task resources exceed case scope", 5)
        deps = [safe_id(x) for x in (dependencies or [])]
        for dep in deps: self._task(dep)
        if parent_id:
            parent = self._task(parent_id)
            if parent["owner_session"] != session["session_id"]:
                raise ACPError("delegation requires parent task ownership", 5)
            config, _ = _config()
            if not config.get("delegation", {}).get("enabled", False): raise ACPError("delegation disabled", 5)
            if parent.get("delegation_depth", 0) >= config["delegation"]["maximum_depth"]:
                raise ACPError("delegation depth exceeded", 5)
            if risk != parent["risk"] or project != parent["project"]:
                raise ACPError("delegation cannot change risk or project", 5)
        tid = str(uuid.uuid4())
        record = {"protocol_version": "1.0", "task_id": tid, "title": title,
                  "description": description, "objective": objective, "project": project or session["project"],
                  "acceptance_criteria": acceptance, "dependencies": deps, "required_role": required_role,
                  "capabilities_required": capabilities or [], "resources": normalized_resources,
                  "risk": risk, "priority": priority, "parent_id": parent_id,
                  "case_id": case_id,
                  "delegation_depth": (parent.get("delegation_depth", 0) + 1) if parent_id else 0,
                  "assigner_principal": identity(), "assigner_session": session["session_id"],
                  "assigner_agent": actor_id, "assigner_role": session["role"],
                  "owner_principal": None, "owner_session": None, "owner_agent": None,
                  "recipient": None, "assignment_mode": None, "state": "DRAFT",
                  "execution_epoch": 0, "progress_reports": [], "results": [],
                  "created_at": utc(), "updated_at": utc(), "revision": 0}
        self.s.publish(f"tasks/registry/{tid}.json", record)
        event(self.s, "TASK_CREATED", task_id=tid, session_id=session["session_id"])
        audit(self.s, actor_id, "distributed_task.create", "ok", task_id=tid)
        return record

    def _allow_assignment(self, task: dict, agent: dict, session: dict, mode: str,
                          recipient: str, config: dict, path: Path) -> None:
        if task["assigner_principal"] != identity() or task["assigner_session"] != session["session_id"]:
            raise ACPError("not the authorized assigner", 5)
        if not config.get("enabled", False): raise ACPError("task assignment disabled", 5)
        if mode not in MODES: raise ACPError("unsupported assignment mode")
        if mode not in ("USER_ASSIGNMENT", "DIRECT_SESSION"):
            raise ACPError("assignment mode not yet enabled", 5)
        target_principal = recipient
        if mode == "DIRECT_SESSION":
            target = self.s.read(f"sessions/{safe_id(recipient)}.json")
            target_principal = target["principal"]
            if task["project"] and target["project"] != task["project"]:
                raise ACPError("target session project mismatch", 5)
            candidates = [x for x in Presence(self.s).list() if x["session_id"] == recipient]
            if (not candidates or candidates[0]["connection"] != "ONLINE"
                    or candidates[0]["availability"] != "AVAILABLE"
                    or candidates[0]["capacity"]["remaining"] < 1):
                raise ACPError("target session unavailable", 3)
            if task["required_role"] and target["role"] != task["required_role"]:
                raise ACPError("target role mismatch", 5)
            if task.get("case_id") and target.get("active_case_id") != task["case_id"]:
                raise ACPError("target session not active in case", 5)
        if task.get("case_id"):
            from acp.development_cases.manager import Cases
            case = Cases(self.s).read(task["case_id"])
            if target_principal not in case["members"]:
                raise ACPError("target user is not a case member", 5)
            if task["required_role"] and task["required_role"] not in case["members"][target_principal]["roles"]:
                raise ACPError("target case role mismatch", 5)
        if target_principal != identity():
            cross = config.get("cross_user", {})
            if not cross.get("enabled", False) or not _trusted_cross_user(path):
                raise ACPError("cross-user assignment requires trusted administrator policy", 5)
            grants = cross.get("grants", [])
            if not any(g.get("assigner") == identity() and g.get("recipient") == target_principal
                       and g.get("project") == task["project"] and session["role"] in g.get("roles", [])
                       and task["risk"] in g.get("risks", []) for g in grants):
                raise ACPError("cross-user assignment authority missing", 5)
        if task["risk"] in ("HIGH", "CRITICAL"):
            raise ACPError("high-risk assignment requires approval integration", 5)

    def assign(self, task_id: str, actor_id: str, *, mode: str, recipient: str) -> dict:
        agent, session = self._actor(actor_id)
        config, policy_path = _config()
        task = self._task(task_id)
        self._allow_assignment(task, agent, session, mode, recipient, config, policy_path)
        route = {"type": "SESSION" if mode == "DIRECT_SESSION" else "USER", "value": recipient}
        def change(t):
            if t["state"] == "PENDING_ACCEPTANCE" and t.get("recipient") == route:
                return t
            if t["state"] != "DRAFT": raise ACPError("task already assigned", 3)
            t["recipient"] = route; t["assignment_mode"] = mode
            t["state"] = "PENDING_ACCEPTANCE"; t["assigned_at"] = utc(); t["updated_at"] = utc()
            return t
        result = self.s.mutate(f"tasks/registry/{safe_id(task_id)}.json", change)
        self._route(result)
        event(self.s, "TASK_ASSIGNMENT_PENDING", task_id=task_id,
              session_id=session["session_id"], recipient=route)
        audit(self.s, actor_id, "distributed_task.assign", "ok", task_id=task_id, recipient=route)
        return result

    def _route(self, task: dict) -> None:
        recipient = task.get("recipient")
        if not recipient: return
        path = f"tasks/mailboxes/{recipient['type'].lower()}s/{_key(recipient['value'])}/{task['task_id']}.json"
        try: self.s.publish(path, {"task_id": task["task_id"]})
        except ACPError as exc:
            if exc.code != 3: raise

    def reconcile_routes(self) -> dict:
        repaired = 0
        for task in self.s.list("tasks/registry"):
            recipient = task.get("recipient")
            if not recipient: continue
            path = f"tasks/mailboxes/{recipient['type'].lower()}s/{_key(recipient['value'])}/{task['task_id']}.json"
            try: self.s.read(path)
            except ACPError as exc:
                if exc.code != 3: raise
                self._route(task); repaired += 1
        return {"repaired_task_routes": repaired}

    def inbox(self, session_id: str) -> list[dict]:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity(): raise ACPError("task inbox denied", 5)
        paths = (f"tasks/mailboxes/users/{_key(identity())}",
                 f"tasks/mailboxes/sessions/{_key(session_id)}")
        ids = {x["task_id"] for path in paths for x in self.s.list(path)}
        return [t for tid in sorted(ids) if (t := self._task(tid))["state"] == "PENDING_ACCEPTANCE"
                and (not t.get("case_id") or t["case_id"] == session.get("active_case_id"))]

    def _eligible(self, task: dict, session: dict) -> None:
        if task.get("case_id"):
            from acp.development_cases.manager import Cases
            case = Cases(self.s).require_member(task["case_id"], role=session["role"])
            if case["project"] != session["project"] or session.get("active_case_id") != task["case_id"]:
                raise ACPError("recipient session has no active case authorization", 5)
        recipient = task["recipient"]
        if recipient["type"] == "USER" and recipient["value"] != identity():
            raise ACPError("task belongs to another user", 5)
        if recipient["type"] == "SESSION" and recipient["value"] != session["session_id"]:
            raise ACPError("task belongs to another session", 5)
        if task["required_role"] and task["required_role"] != session["role"]:
            raise ACPError("required role missing", 5)
        if task["project"] and task["project"] != session["project"]:
            raise ACPError("project mismatch", 5)
        agent = self.s.read(f"agents/registry/{safe_id(session['agent_id'])}.json")
        if not set(task["capabilities_required"]) <= set(agent.get("capabilities", [])):
            raise ACPError("required capability missing", 5)
        from acp.roles.access import QA
        if session["role"] in QA and any(not (x.split(":", 1)[-1].startswith("tests/") or
                                             x.split(":", 1)[-1].startswith("test/"))
                                         for x in task["resources"]):
            raise ACPError("QA session cannot accept production resource task", 5)

    def accept(self, task_id: str, session_id: str, *, reject: bool = False) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in ("OFFLINE", "STALE", "TERMINATED"):
            raise ACPError("receiver session inactive", 5)
        agent = own_agent(self.s, session["agent_id"])
        presence = next((x for x in Presence(self.s).list() if x["session_id"] == session_id), None)
        if not reject and (not presence or presence["connection"] != "ONLINE"
                           or presence["availability"] != "AVAILABLE"
                           or presence["capacity"]["remaining"] < 1):
            raise ACPError("receiver unavailable", 3)
        def change(t):
            if t["state"] != "PENDING_ACCEPTANCE": raise ACPError("task already accepted or unavailable", 3)
            self._eligible(t, session)
            if reject:
                t["state"] = "REJECTED"
            else:
                t["state"] = "ACCEPTED"; t["owner_principal"] = identity()
                t["owner_session"] = session_id; t["owner_agent"] = agent["agent_id"]
                t["execution_epoch"] += 1
            t["updated_at"] = utc()
            return t
        result = self.s.mutate(f"tasks/registry/{safe_id(task_id)}.json", change)
        event(self.s, "TASK_REJECTED" if reject else "TASK_ACCEPTED", task_id=task_id,
              session_id=session_id, execution_epoch=result["execution_epoch"])
        audit(self.s, agent["agent_id"], "distributed_task.reject" if reject else "distributed_task.accept",
              "ok", task_id=task_id)
        return result

    def start(self, task_id: str, session_id: str, epoch: int) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity(): raise ACPError("session principal mismatch", 5)
        def change(t):
            if t["owner_session"] != session_id or t["execution_epoch"] != epoch:
                raise ACPError("task execution authority expired", 5)
            if t["state"] not in ("ACCEPTED", "READY", "WAITING_DEPENDENCY"):
                raise ACPError("task cannot start", 3)
            if t.get("case_id"):
                from acp.development_cases.manager import Cases
                cases = Cases(self.s)
                case = cases.require_member(t["case_id"], role=session["role"])
                if case["state"] not in ("READY", "IN_PROGRESS") or not cases.approval_valid(case):
                    raise ACPError("case not approved for execution", 5)
                if any(cases.read(dep)["state"] != "CLOSED" for dep in case["dependencies"]):
                    t["state"] = "WAITING_DEPENDENCY"
                    t["updated_at"] = utc()
                    return t
            if any(self._task(dep)["state"] not in ("VERIFIED", "CLOSED") for dep in t["dependencies"]):
                t["state"] = "WAITING_DEPENDENCY"
            else:
                t["state"] = "IN_PROGRESS"
            t["updated_at"] = utc()
            return t
        result = self.s.mutate(f"tasks/registry/{safe_id(task_id)}.json", change)
        event(self.s, "TASK_DEPENDENCY_BLOCKED" if result["state"] == "WAITING_DEPENDENCY" else "TASK_STARTED",
              task_id=task_id, session_id=session_id)
        return result

    def progress(self, task_id: str, session_id: str, epoch: int, report: dict) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity(): raise ACPError("session principal mismatch", 5)
        if not isinstance(report, dict) or not report.get("summary"):
            raise ACPError("structured progress summary required")
        def change(t):
            if t["owner_session"] != session_id or t["execution_epoch"] != epoch:
                raise ACPError("task execution authority expired", 5)
            if t["state"] != "IN_PROGRESS": raise ACPError("task not in progress", 3)
            t["progress_reports"].append({"reported_at": utc(), "session_id": session_id,
                                          "declared": report, "verified": False})
            t["updated_at"] = utc()
            return t
        result = self.s.mutate(f"tasks/registry/{safe_id(task_id)}.json", change)
        event(self.s, "TASK_PROGRESS_UPDATED", task_id=task_id, session_id=session_id)
        return result

    def submit_result(self, task_id: str, session_id: str, epoch: int, result: dict) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity(): raise ACPError("session principal mismatch", 5)
        if not isinstance(result, dict) or not result.get("evidence") or not result.get("deliverables"):
            raise ACPError("result requires deliverables and evidence")
        def change(t):
            if t["owner_session"] != session_id or t["execution_epoch"] != epoch:
                raise ACPError("task execution authority expired", 5)
            if t["state"] != "IN_PROGRESS": raise ACPError("task not in progress", 3)
            if t.get("case_id"):
                from acp.development_cases.manager import Cases
                cases = Cases(self.s)
                case = cases.require_member(t["case_id"], role=session["role"])
                if case["state"] not in ("IN_PROGRESS", "UNDER_REVIEW") or not cases.approval_valid(case):
                    raise ACPError("case execution authority invalid", 5)
            if any(self._task(dep)["state"] not in ("VERIFIED", "CLOSED") for dep in t["dependencies"]):
                raise ACPError("dependency incomplete", 3)
            t["results"].append({"submitted_at": utc(), "session_id": session_id,
                                  "declared": result, "verified": False})
            t["state"] = "UNDER_REVIEW"; t["updated_at"] = utc()
            return t
        updated = self.s.mutate(f"tasks/registry/{safe_id(task_id)}.json", change)
        event(self.s, "TASK_READY_FOR_REVIEW", task_id=task_id, session_id=session_id)
        audit(self.s, session["agent_id"], "distributed_task.submit_result", "ok", task_id=task_id)
        return updated
