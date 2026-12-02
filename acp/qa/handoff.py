"""Receiver-accepted task transfer, with no implicit permission transfer."""
import uuid
from acp.core import Messenger, audit, own_agent
from acp.storage import ACPError, Storage, safe_id, utc

class Handoffs:
    def __init__(self, s: Storage): self.s = s

    def propose(self, task_id: str, source: str, target: str, checkpoint_id: str, note: str = "") -> dict:
        source_agent = own_agent(self.s, source)
        task = self.s.read(f"tasks/{safe_id(task_id)}.json")
        target_agent = self.s.read(f"agents/registry/{safe_id(target)}.json")
        if task["owner"] != source or target == source: raise ACPError("invalid task handoff owner", 5)
        checkpoint = self.s.read(f"checkpoints/{safe_id(checkpoint_id)}.json")
        if checkpoint["session_id"] != source_agent["session_id"]:
            raise ACPError("checkpoint belongs to another session", 5)
        from acp.checkpoints.manager import Checkpoints
        if not Checkpoints(self.s).verify(checkpoint_id)["valid"]:
            raise ACPError("checkpoint integrity failure", 5)
        hid = str(uuid.uuid4())
        record = {"handoff_id": hid, "task_id": task_id, "source": source, "target": target,
                  "source_session": source_agent["session_id"], "target_session": target_agent["session_id"],
                  "checkpoint_id": checkpoint_id, "note": note, "state": "OFFERED", "created_at": utc(),
                  "revision": 0}
        self.s.publish(f"handoffs/{hid}.json", record)
        Messenger(self.s).send(source, [target], "TASK_REQUEST", {"handoff_id": hid, "task_id": task_id})
        audit(self.s, source, "qa.handoff.propose", "ok", handoff_id=hid)
        return record

    def accept(self, handoff_id: str, target: str) -> dict:
        target_agent = own_agent(self.s, target)
        with self.s.guard("handoff-" + safe_id(handoff_id)[:24]):
            record = self.s.read(f"handoffs/{handoff_id}.json")
            if record["target"] != target or record["target_session"] != target_agent["session_id"]:
                raise ACPError("handoff recipient mismatch", 5)
            if record["state"] != "OFFERED": raise ACPError("handoff already processed", 3)
            task = self.s.read(f"tasks/{record['task_id']}.json")
            if task["owner"] not in (record["source"], target):
                raise ACPError("task owner changed", 3)
            if task["owner"] == target and task.get("handoff_id") != handoff_id:
                raise ACPError("task transferred through another operation", 3)
            # Resource leases remain with the old session; receiver must acquire new leases.
            def transfer(t):
                if t["owner"] != record["source"]:
                    raise ACPError("task owner changed during transfer", 3)
                return {**t, "owner": target, "handoff_id": handoff_id,
                        "state": "ASSIGNED", "updated_at": utc()}
            if task["owner"] == record["source"]:
                self.s.mutate(f"tasks/{record['task_id']}.json", transfer)
            result = self.s.mutate(f"handoffs/{handoff_id}.json",
                                   lambda h: {**h, "state": "ACCEPTED", "accepted_at": utc()})
        audit(self.s, target, "qa.handoff.accept", "ok", handoff_id=handoff_id)
        return result
