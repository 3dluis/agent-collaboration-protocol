"""Persistent emergency change records with explicit state transitions."""
import uuid
from pathlib import Path
import subprocess

from acp.core import Tasks, audit, event, own_agent
from acp.storage import ACPError, Storage, safe_id, utc
from .classification import classify

TRANSITIONS = {"PROPOSED": {"PLANNED", "CANCELLED"},
               "PLANNED": {"IMPLEMENTING", "BLOCKED", "CANCELLED"},
               "IMPLEMENTING": {"VALIDATING", "BLOCKED", "CANCELLED"},
               "VALIDATING": {"AWAITING_APPROVAL", "BLOCKED"},
               "AWAITING_APPROVAL": {"READY_TO_MERGE", "BLOCKED"},
               "READY_TO_MERGE": {"INTEGRATED", "BLOCKED"},
               "INTEGRATED": {"POST_REVIEW"}, "POST_REVIEW": {"CLOSED", "BLOCKED"},
               "BLOCKED": {"PLANNED", "IMPLEMENTING", "VALIDATING", "CANCELLED"},
               "CLOSED": set(), "CANCELLED": set()}

class Changes:
    def __init__(self, s: Storage): self.s = s

    def create(self, actor: str, change_type: str, title: str, description: str, impact: str,
               acceptance: str, *, incident_id: str | None = None, base_ref: str | None = None,
               factors: dict | None = None, risk: str = "LOW", urgency: str = "NORMAL",
               environment: str = "development", repo: Path | None = None) -> dict:
        agent = own_agent(self.s, actor)
        from acp.roles.access import authorize
        authorize(self.s, agent["session_id"], "CREATE", Path(repo or Path.cwd()).resolve(strict=True),
                  "changes/emergency-record.json")
        if not all(isinstance(x, str) and x.strip() for x in (title, description, impact, acceptance)):
            raise ACPError("change plan needs title, description, impact and acceptance")
        factors = dict(factors or {})
        if change_type in ("HOTFIX", "EMERGENCY_CHANGE", "SECURITY_PATCH", "ROLLBACK") and not incident_id:
            raise ACPError("incident ID required for urgent change", 5)
        if change_type in ("HOTFIX", "SECURITY_PATCH", "ROLLBACK") and not base_ref:
            raise ACPError("affected release/tag/commit required", 5)
        base_oid = None
        if base_ref:
            project_repo = Path(repo or Path.cwd()).resolve(strict=True)
            resolved = subprocess.run(["git", "rev-parse", "--verify", "--end-of-options",
                                       base_ref + "^{commit}"], cwd=project_repo,
                                      capture_output=True, text=True)
            if resolved.returncode: raise ACPError("affected Git base does not resolve to commit", 3)
            base_oid = resolved.stdout.strip()
        if incident_id:
            incident = self.s.read(f"changes/incidents/{safe_id(incident_id)}.json")
            if incident["environment"] != environment: raise ACPError("incident environment mismatch", 5)
            from acp.risk.classification import LEVELS
            current = factors.get("availability", "LOW")
            factors["availability"] = max((current, incident["severity"]), key=LEVELS.__getitem__)
        classification = classify(change_type, factors, risk, urgency, environment=environment)
        task = Tasks(self.s).create(actor, title, priority=classification["priority"],
                                    acceptance=acceptance, impact=impact)
        Tasks(self.s).claim(task["task_id"], actor)
        cid = str(uuid.uuid4())
        record = {"change_id": cid, "task_id": task["task_id"], "actor": actor,
                  "principal": agent["os_identity"], "session_id": agent["session_id"],
                  "title": title, "description": description, "impact": impact,
                  "acceptance": acceptance, "incident_id": incident_id, "base_ref": base_ref,
                  "base_oid": base_oid,
                  "classification": classification, "state": "PROPOSED", "created_at": utc(),
                  "deferred_checks": [], "revision": 0}
        self.s.publish(f"changes/records/{cid}.json", record)
        event(self.s, "EMERGENCY_CHANGE_CREATED", change_id=cid, change_type=change_type)
        audit(self.s, actor, "change.create", "ok", change_id=cid, risk=classification["risk"])
        return record

    def transition(self, change_id: str, actor: str, target: str) -> dict:
        agent = own_agent(self.s, actor)
        def update(c):
            if c["principal"] != agent["os_identity"]: raise ACPError("change belongs to another principal", 5)
            if target not in TRANSITIONS.get(c["state"], set()): raise ACPError("invalid change transition", 3)
            if target == "READY_TO_MERGE":
                from .quality import validate
                validate(self.s, c)
            if target == "INTEGRATED":
                if not any(q.get("change_id") == change_id and q.get("state") == "INTEGRATED"
                           and q.get("source_oid") == c.get("candidate_oid")
                           for q in self.s.list("merge-queues")):
                    raise ACPError("Merge Queue has not integrated this candidate", 5)
            if target == "CLOSED" and (any(x["state"] != "COMPLETED" for x in c.get("deferred_checks", []))
                                       or not c.get("post_review_id")):
                raise ACPError("post-review obligations pending", 5)
            c["state"] = target; c["updated_at"] = utc()
            return c
        result = self.s.mutate(f"changes/records/{safe_id(change_id)}.json", update)
        audit(self.s, actor, "change.transition", "ok", change_id=change_id, state=target)
        return result

    def evidence(self, change_id: str, actor: str, workspace_id: str, *,
                 run_ids: list[str] | None = None, review_id: str | None = None,
                 certification_id: str | None = None, authorization_id: str | None = None,
                 rollback_plan: str = "") -> dict:
        agent = own_agent(self.s, actor)
        from acp.workspace.manager import WorkspaceManager, git
        from pathlib import Path
        workspace = WorkspaceManager(self.s).validate(workspace_id, agent["session_id"])
        def change(c):
            if c["actor"] != actor or c["task_id"] != workspace["task_id"]:
                raise ACPError("change/workspace ownership mismatch", 5)
            if c["state"] not in ("IMPLEMENTING", "VALIDATING", "AWAITING_APPROVAL"):
                raise ACPError("change not ready for evidence", 3)
            c.update(workspace_id=workspace_id, candidate_oid=git(Path(workspace["path"]), "rev-parse", "HEAD"),
                     run_ids=run_ids or [], review_id=review_id, certification_id=certification_id,
                     authorization_id=authorization_id, rollback_plan=rollback_plan)
            return c
        result = self.s.mutate(f"changes/records/{safe_id(change_id)}.json", change)
        audit(self.s, actor, "change.evidence", "ok", change_id=change_id)
        return result

    def workspace(self, change_id: str, actor: str, repo: Path, root: Path | None = None,
                  isolation: str = "auto") -> dict:
        agent = own_agent(self.s, actor)
        change = self.s.read(f"changes/records/{safe_id(change_id)}.json")
        if change["actor"] != actor or change["session_id"] != agent["session_id"]:
            raise ACPError("change belongs to another session", 5)
        if change["state"] not in ("PROPOSED", "PLANNED") or change.get("workspace_id"):
            raise ACPError("change workspace already in use", 3)
        from acp.workspace.manager import WorkspaceManager
        workspace = WorkspaceManager(self.s, repo).create(agent["session_id"], change["task_id"],
                                                        base=change.get("base_oid") or "HEAD",
                                                        root=root, isolation=isolation)
        self.s.mutate(f"changes/records/{change_id}.json",
                      lambda c: {**c, "workspace_id": workspace["workspace_id"],
                                 "state": "PLANNED", "updated_at": utc()})
        audit(self.s, actor, "change.workspace", "ok", change_id=change_id,
              workspace_id=workspace["workspace_id"])
        return workspace

    def defer_check(self, change_id: str, actor: str, check_name: str, justification: str,
                    deadline: str, authorization_id: str) -> dict:
        from datetime import datetime, timezone
        from acp.execution.gate import ExecutionGate
        agent = own_agent(self.s, actor)
        if check_name in ("diff", "unit", "security", "review", "qa", "rollback"):
            raise ACPError("mandatory check cannot be deferred", 5)
        if not check_name or not justification.strip(): raise ACPError("deferred check needs justification")
        try: due = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        except ValueError as exc: raise ACPError("invalid deadline") from exc
        if due.tzinfo is None or due <= datetime.now(timezone.utc): raise ACPError("deadline must be in future")
        ExecutionGate(self.s).validate(authorization_id, actor, "change.defer", change_id)
        followup = Tasks(self.s).create(actor, f"Deferred validation: {check_name}",
                                        acceptance="Validation evidence for " + change_id)
        def update(c):
            if c["session_id"] != agent["session_id"]: raise ACPError("change session mismatch", 5)
            if any(x["check_name"] == check_name for x in c["deferred_checks"]):
                raise ACPError("check already deferred", 3)
            c["deferred_checks"].append({"check_name": check_name, "justification": justification,
                                         "deadline": deadline, "authorization_id": authorization_id,
                                         "followup_task_id": followup["task_id"], "state": "PENDING"})
            return c
        result = self.s.mutate(f"changes/records/{safe_id(change_id)}.json", update)
        audit(self.s, actor, "change.defer_check", "ok", change_id=change_id, check_name=check_name)
        return result

    def complete_deferred(self, change_id: str, actor: str, check_name: str, run_id: str) -> dict:
        agent = own_agent(self.s, actor)
        run = self.s.read(f"qa/test-runs/{safe_id(run_id)}.json")
        def update(c):
            if c["session_id"] != agent["session_id"]: raise ACPError("change session mismatch", 5)
            if run.get("commit") != c.get("candidate_oid") or run.get("outcome") != "PASSED":
                raise ACPError("deferred test does not cover candidate", 5)
            match = next((x for x in c["deferred_checks"] if x["check_name"] == check_name), None)
            if not match or match["state"] != "PENDING": raise ACPError("no pending deferred check", 3)
            match["state"] = "COMPLETED"; match["run_id"] = run_id; match["completed_at"] = utc()
            return c
        result = self.s.mutate(f"changes/records/{safe_id(change_id)}.json", update)
        audit(self.s, actor, "change.complete_deferred", "ok", change_id=change_id, check_name=check_name)
        return result
