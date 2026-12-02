"""Persistent incident and post-incident records."""
import uuid

from acp.core import Tasks, audit, event, own_agent
from acp.storage import ACPError, Storage, safe_id, utc

SEVERITIES = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}

class Incidents:
    def __init__(self, s: Storage): self.s = s

    def create(self, actor: str, title: str, impact: str, severity: str, environment: str) -> dict:
        agent = own_agent(self.s, actor)
        if not title.strip() or not impact.strip() or severity not in SEVERITIES:
            raise ACPError("incident details invalid")
        if environment not in ("development", "test", "staging", "production"):
            raise ACPError("invalid incident environment")
        iid = str(uuid.uuid4())
        record = {"incident_id": iid, "title": title, "impact": impact, "severity": severity,
                  "environment": environment, "reporter": actor, "principal": agent["os_identity"],
                  "state": "OPEN", "created_at": utc(), "revision": 0}
        self.s.publish(f"changes/incidents/{iid}.json", record)
        audit(self.s, actor, "change.incident.create", "ok", incident_id=iid)
        event(self.s, "INCIDENT_REPORTED", incident_id=iid, severity=severity)
        return record

    def review(self, change_id: str, actor: str, *, cause: str, impact: str,
               lessons: str, actions: list[str]) -> dict:
        agent = own_agent(self.s, actor)
        change = self.s.read(f"changes/records/{safe_id(change_id)}.json")
        if change["state"] != "POST_REVIEW": raise ACPError("change not in post-review", 3)
        if change["classification"]["risk"] in ("HIGH", "CRITICAL") and change["principal"] == agent["os_identity"]:
            raise ACPError("high-risk post-review needs independent principal", 5)
        if not cause.strip() or not impact.strip() or not lessons.strip():
            raise ACPError("post-review details required")
        followups = []
        for title in actions:
            if not title.strip(): raise ACPError("empty follow-up action")
            task = Tasks(self.s).create(actor, title, acceptance="Follow-up evidence recorded")
            followups.append(task["task_id"])
        rid = str(uuid.uuid4())
        record = {"review_id": rid, "change_id": change_id, "incident_id": change.get("incident_id"),
                  "cause": cause, "impact": impact, "lessons": lessons, "followup_tasks": followups,
                  "deferred_checks": change.get("deferred_checks", []), "reviewer": actor,
                  "principal": agent["os_identity"], "created_at": utc()}
        self.s.publish(f"changes/post-reviews/{rid}.json", record)
        self.s.mutate(f"changes/records/{change_id}.json",
                      lambda c: {**c, "post_review_id": rid})
        audit(self.s, actor, "change.post_review", "ok", change_id=change_id, review_id=rid)
        return record
