"""Configurable Definition of Ready and Done on ACP task transitions."""
import json
from pathlib import Path

from acp.storage import ACPError, Storage

def policy() -> dict:
    return json.loads((Path(__file__).resolve().parents[2] / "config/acp/quality.json").read_text())

def check(s: Storage, task: dict, phase: str) -> dict:
    config = policy()
    if not config.get("enabled", False): return {"allowed": True, "enabled": False, "phase": phase}
    if phase not in ("ready", "done"): raise ACPError("unknown quality gate")
    rules = config[phase]
    failures = []
    if phase == "ready":
        if rules.get("acceptance_required") and not task.get("acceptance", "").strip():
            failures.append("acceptance_missing")
        if rules.get("dependencies_complete"):
            for dep in task.get("dependencies", []):
                if s.read(f"tasks/{dep}.json")["state"] != "COMPLETED":
                    failures.append("dependency_incomplete:" + dep)
    else:
        if rules.get("passing_test_required") and not any(
                r.get("task_id") == task["task_id"] and r.get("outcome") == "PASSED"
                for r in s.list("qa/test-runs")):
            failures.append("passing_test_missing")
        if not rules.get("open_defects_allowed", False) and any(
                d.get("task_id") == task["task_id"] and d.get("state") not in ("CLOSED", "REJECTED", "DEFERRED")
                for d in s.list("defects")):
            failures.append("open_defect")
        if rules.get("review_required") and not task.get("review_id"):
            failures.append("review_missing")
    return {"allowed": not failures, "enabled": True, "phase": phase, "failures": failures}

def require(s: Storage, task: dict, phase: str) -> None:
    result = check(s, task, phase)
    if not result["allowed"]: raise ACPError("quality gate blocked: " + ",".join(result["failures"]), 5)
