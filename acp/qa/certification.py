"""Independent QA certification bound to exact Git commit and test runs."""
import subprocess
import uuid
from pathlib import Path

from acp.core import audit, own_agent
from acp.storage import ACPError, Storage, safe_id, utc
from acp.consistency.environment import compare as environment_compare

class Certifications:
    def __init__(self, s: Storage): self.s = s

    def request(self, requester: str, task_id: str, commit: str, run_ids: list[str]) -> dict:
        agent = own_agent(self.s, requester)
        task = self.s.read(f"tasks/{safe_id(task_id)}.json")
        if task["owner"] != requester: raise ACPError("only task owner may request certification", 5)
        if not run_ids: raise ACPError("certification requires test runs", 5)
        fingerprints = []
        for run_id in run_ids:
            run = self.s.read(f"qa/test-runs/{safe_id(run_id)}.json")
            if run["commit"] != commit or run["outcome"] != "PASSED" or run.get("task_id") != task_id:
                raise ACPError("test run does not cover candidate", 5)
            if not run.get("environment") or not run.get("environment_after", {}).get("matches"):
                raise ACPError("test run lacks stable environment fingerprint", 5)
            fingerprints.append(run["environment"]["sha256"])
        if len(set(fingerprints)) != 1:
            raise ACPError("test runs used different environments", 5)
        cid = str(uuid.uuid4())
        record = {"certification_id": cid, "task_id": task_id, "commit": commit,
                  "run_ids": run_ids, "environment_sha256": fingerprints[0],
                  "requester": requester, "requester_principal": agent["os_identity"],
                  "state": "PENDING", "created_at": utc(), "revision": 0}
        self.s.publish(f"qa/certifications/{cid}.json", record)
        audit(self.s, requester, "qa.certification.request", "ok", certification_id=cid)
        return record

    def certify(self, certification_id: str, reviewer: str, repo: Path) -> dict:
        agent = own_agent(self.s, reviewer)
        session = self.s.read(f"sessions/{agent['session_id']}.json")
        if session["role"] not in ("QA_LEAD", "QA_AUTOMATION_ENGINEER", "QA_ANALYST"):
            raise ACPError("certifier lacks QA role", 5)
        path = f"qa/certifications/{safe_id(certification_id)}.json"
        record = self.s.read(path)
        if agent["os_identity"] == record["requester_principal"]:
            raise ACPError("self certification prohibited", 5)
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True)
        if head.returncode or head.stdout.strip() != record["commit"]:
            raise ACPError("candidate Git commit changed", 3)
        for run_id in record["run_ids"]:
            run = self.s.read(f"qa/test-runs/{safe_id(run_id)}.json")
            if (run.get("commit") != record["commit"] or run.get("outcome") != "PASSED"
                    or run.get("task_id") != record["task_id"]
                    or not run.get("environment_after", {}).get("matches")
                    or run.get("environment", {}).get("sha256") != record.get("environment_sha256")
                    or not environment_compare(run["environment"], repo)["matches"]):
                raise ACPError("QA environment changed since test run", 5)
        if any(d.get("task_id") == record["task_id"] and d["state"] not in ("CLOSED", "REJECTED", "DEFERRED")
               for d in self.s.list("defects")):
            raise ACPError("open defects block certification", 5)
        def change(c):
            if c["state"] != "PENDING": raise ACPError("certification already resolved", 3)
            c["state"] = "CERTIFIED"; c["certifier"] = reviewer
            c["certifier_principal"] = agent["os_identity"]; c["certified_at"] = utc()
            return c
        result = self.s.mutate(path, change)
        audit(self.s, reviewer, "qa.certification.certify", "ok", certification_id=certification_id)
        return result

    def validate(self, certification_id: str, repo: Path) -> dict:
        record = self.s.read(f"qa/certifications/{safe_id(certification_id)}.json")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True)
        valid = (record["state"] == "CERTIFIED" and head.returncode == 0
                 and head.stdout.strip() == record["commit"])
        if valid:
            for run_id in record["run_ids"]:
                run = self.s.read(f"qa/test-runs/{safe_id(run_id)}.json")
                try:
                    environment_valid = (run.get("environment", {}).get("sha256") == record.get("environment_sha256")
                                         and environment_compare(run["environment"], repo)["matches"])
                except (ACPError, KeyError, OSError, ValueError):
                    environment_valid = False
                if (run.get("commit") != record["commit"] or run.get("outcome") != "PASSED"
                        or run.get("task_id") != record["task_id"]
                        or not run.get("environment_after", {}).get("matches") or not environment_valid):
                    valid = False
            if any(d.get("task_id") == record["task_id"]
                   and d["state"] not in ("CLOSED", "REJECTED", "DEFERRED") for d in self.s.list("defects")):
                valid = False
        return {"valid": valid, "certification": record}
