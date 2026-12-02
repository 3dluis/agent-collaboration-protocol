"""Append-only requirement-to-evidence links and gap reports."""
import uuid

from acp.core import audit, own_agent
from acp.storage import ACPError, Storage, safe_id, utc

KINDS = set("REQUIREMENT OPENSPEC ACCEPTANCE PLAN TASK IMPLEMENTATION COMMIT TEST_CASE TEST_RUN EVIDENCE DEFECT FIX CERTIFICATION".split())

class Traceability:
    def __init__(self, s: Storage): self.s = s

    def link(self, actor: str, source_kind: str, source_id: str,
             target_kind: str, target_id: str, relation: str) -> dict:
        agent = own_agent(self.s, actor)
        if source_kind not in KINDS or target_kind not in KINDS:
            raise ACPError("invalid traceability kind")
        safe_id(source_id); safe_id(target_id)
        if not relation or len(relation) > 64: raise ACPError("invalid relation")
        if source_kind == "TASK": self.s.read(f"tasks/{source_id}.json")
        if target_kind == "TASK": self.s.read(f"tasks/{target_id}.json")
        if source_kind == "DEFECT": self.s.read(f"defects/{source_id}.json")
        if target_kind == "DEFECT": self.s.read(f"defects/{target_id}.json")
        key = f"{source_kind}:{source_id}:{target_kind}:{target_id}:{relation}"
        from acp.storage import digest
        lid = digest(key)
        record = {"link_id": lid, "source": {"kind": source_kind, "id": source_id},
                  "target": {"kind": target_kind, "id": target_id}, "relation": relation,
                  "principal": agent["os_identity"], "session_id": agent["session_id"], "at": utc()}
        with self.s.guard("trace-" + lid[:24]):
            path = f"traceability/{lid}.json"
            try:
                return self.s.read(path)
            except ACPError as exc:
                if exc.code != 3: raise
            self.s.publish(path, record)
        audit(self.s, actor, "qa.trace.link", "ok", link_id=lid)
        return record

    def query(self, kind: str, identifier: str) -> list[dict]:
        if kind not in KINDS: raise ACPError("invalid traceability kind")
        safe_id(identifier)
        return [x for x in self.s.list("traceability") if
                (x["source"] == {"kind": kind, "id": identifier}
                 or x["target"] == {"kind": kind, "id": identifier})]

    def gaps(self) -> dict:
        links = self.s.list("traceability")
        linked_tests = {x["source"]["id"] for x in links if x["source"]["kind"] == "TASK"
                        and x["target"]["kind"] in ("TEST_CASE", "TEST_RUN")}
        linked_tests |= {x["target"]["id"] for x in links if x["target"]["kind"] == "TASK"
                         and x["source"]["kind"] in ("TEST_CASE", "TEST_RUN")}
        return {"tasks_without_test_link": [t["task_id"] for t in self.s.list("tasks")
                                            if t["task_id"] not in linked_tests],
                "defects_without_task": [d["defect_id"] for d in self.s.list("defects")
                                         if not d.get("task_id")], "links": len(links)}
