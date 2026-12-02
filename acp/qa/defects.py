"""Persistent defects and explicit retest transitions."""
import uuid
from acp.core import audit, own_agent, Messenger
from acp.storage import ACPError, Storage, safe_id, utc

STATES = {"OPEN": {"TRIAGE", "ASSIGNED", "REJECTED"}, "TRIAGE": {"ASSIGNED", "REJECTED", "DEFERRED"},
          "ASSIGNED": {"IN_PROGRESS", "DEFERRED"}, "IN_PROGRESS": {"FIX_READY", "DEFERRED"},
          "FIX_READY": {"READY_FOR_RETEST"}, "READY_FOR_RETEST": {"RETESTING"},
          "RETESTING": {"VERIFIED", "REOPENED"}, "VERIFIED": {"CLOSED", "REOPENED"},
          "REOPENED": {"ASSIGNED", "IN_PROGRESS"}, "DEFERRED": {"ASSIGNED"},
          "CLOSED": set(), "REJECTED": set()}

class Defects:
    def __init__(self, s: Storage): self.s = s

    def create(self, reporter: str, title: str, expected: str, actual: str, *,
               task_id: str | None = None, assignee: str | None = None, evidence: list[str] | None = None) -> dict:
        agent = own_agent(self.s, reporter)
        if not title.strip() or not expected.strip() or not actual.strip(): raise ACPError("defect detail required")
        if task_id: self.s.read(f"tasks/{safe_id(task_id)}.json")
        if assignee: self.s.read(f"agents/registry/{safe_id(assignee)}.json")
        did = str(uuid.uuid4())
        record = {"defect_id": did, "title": title, "expected": expected, "actual": actual,
                  "reporter": reporter, "reporter_principal": agent["os_identity"],
                  "reporter_session": agent["session_id"], "task_id": task_id, "assignee": assignee,
                  "evidence": evidence or [], "state": "OPEN", "created_at": utc(), "history": [], "revision": 0}
        self.s.publish(f"defects/{did}.json", record)
        if assignee:
            Messenger(self.s).send(reporter, [assignee], "X_DEFECT_CREATED", {"defect_id": did, "task_id": task_id})
        audit(self.s, reporter, "qa.defect.create", "ok", defect_id=did)
        return record

    def transition(self, defect_id: str, actor: str, state: str, *, note: str = "") -> dict:
        agent = own_agent(self.s, actor)
        def change(record):
            if state not in STATES.get(record["state"], set()): raise ACPError("invalid defect transition", 3)
            if state in ("VERIFIED", "CLOSED") and record["assignee"] and agent["os_identity"] == self.s.read(
                    f"agents/registry/{safe_id(record['assignee'])}.json")["os_identity"]:
                raise ACPError("implementer cannot independently verify fix", 5)
            record["history"].append({"from": record["state"], "to": state, "actor": actor,
                                      "principal": agent["os_identity"], "at": utc(), "note": note})
            record["state"] = state
            return record
        result = self.s.mutate(f"defects/{safe_id(defect_id)}.json", change)
        audit(self.s, actor, "qa.defect.transition", "ok", defect_id=defect_id, state=state)
        return result
