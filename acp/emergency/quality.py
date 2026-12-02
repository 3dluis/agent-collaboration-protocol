"""Fast-track validation preserves risk floors and independent controls."""
from pathlib import Path

from acp.core import Reviews
from acp.execution.gate import ExecutionGate
from acp.qa.certification import Certifications
from acp.risk.classification import LEVELS
from acp.storage import ACPError, Storage
from acp.workspace.manager import WorkspaceManager, git

def report(s: Storage, change: dict) -> dict:
    risk = change["classification"]["risk"]
    checks = {}
    workspace_id = change.get("workspace_id")
    if workspace_id:
        try:
            workspace = WorkspaceManager(s).validate(workspace_id, change["session_id"])
            checks["workspace"] = workspace["task_id"] == change["task_id"]
            commit = git(Path(workspace["path"]), "rev-parse", "HEAD")
            checks["candidate"] = change.get("candidate_oid") == commit
        except ACPError:
            checks["workspace"] = False; checks["candidate"] = False
            workspace = None; commit = None
    else:
        checks["workspace"] = False; checks["candidate"] = False
        workspace = None; commit = None
    runs = []
    for run_id in change.get("run_ids", []):
        try: runs.append(s.read(f"qa/test-runs/{run_id}.json"))
        except ACPError: runs.append({})
    checks["focused_tests"] = any(r.get("outcome") == "PASSED" and r.get("task_id") == change["task_id"]
                                   and r.get("commit") == commit for r in runs)
    if LEVELS[risk] >= LEVELS["MEDIUM"]:
        try:
            review_id = change["review_id"]
            review = s.read(f"reviews/{review_id}.json")
            reviewer = s.read(f"agents/registry/{review['reviewer']}.json")
            checks["independent_review"] = (reviewer["os_identity"] != change["principal"]
                                             and Reviews(s).verify(review_id, commit)["valid"])
        except (ACPError, KeyError, TypeError): checks["independent_review"] = False
    if LEVELS[risk] >= LEVELS["HIGH"]:
        try:
            checks["qa_certification"] = Certifications(s).validate(change["certification_id"],
                                                                      Path(workspace["path"]))["valid"]
        except (ACPError, KeyError, TypeError): checks["qa_certification"] = False
        try:
            ExecutionGate(s).validate(change["authorization_id"], change["actor"],
                                      "change.execute", change["change_id"])
            checks["multi_eyes"] = True
        except (ACPError, KeyError, TypeError): checks["multi_eyes"] = False
        checks["rollback_plan"] = bool(change.get("rollback_plan", "").strip())
    return {"passed": all(checks.values()), "checks": checks,
            "risk": risk, "urgency": change["classification"]["urgency"],
            "deferred_checks": change.get("deferred_checks", [])}

def validate(s: Storage, change: dict) -> dict:
    result = report(s, change)
    if not result["passed"]:
        raise ACPError("fast-track gate blocked: " + ",".join(k for k, v in result["checks"].items() if not v), 5)
    return result
