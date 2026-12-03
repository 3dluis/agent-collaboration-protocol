"""Fail-closed preflight; no Git mutation."""
from pathlib import Path
import subprocess

from acp.changesets.manifest import resources
from acp.core import Reviews
from acp.git.branch_manager import git, ref_oid, protected
from acp.git.merge_simulator import simulate
from acp.locking.hierarchy import overlaps
from acp.storage import ACPError, Storage
from acp.workspace.manager import WorkspaceManager
from .test_runner import policy
from acp.dependencies.analyzers import analyze_file
from acp.locking.lease_manager import LeaseManager
from acp.execution.gate import ExecutionGate
from acp.qa.integrity import compare as test_integrity_compare

def execute(s: Storage, entry: dict, *, require_review: bool = True) -> dict:
    checks = {}
    changeset = s.read(f"changesets/{entry['changeset_id']}.json")
    workspace = WorkspaceManager(s).validate(changeset["workspace_id"], entry["session_id"])
    repo = Path(workspace["repo"]); worktree = Path(workspace["path"])
    source_now = git(worktree, "rev-parse", "HEAD")
    target_now = ref_oid(repo, entry["target_branch"])
    checks["source_unchanged"] = source_now == entry["source_oid"]
    checks["target_unchanged"] = target_now == entry["target_oid"]
    checks["clean_worktree"] = not bool(git(worktree, "status", "--porcelain"))
    checks["base_ancestor"] = subprocess.run(["git", "merge-base", "--is-ancestor", workspace["base_commit"], source_now], cwd=repo).returncode == 0
    changed = git(worktree, "diff", "--name-only", workspace["base_commit"], source_now).splitlines()
    checks["declared_impact"] = all(any(overlaps("file:" + file.casefold(), r) for r in changeset["resources"]) for file in changed)
    try:
        from acp.consistency.ownership import Ownership
        owners = Ownership(s, Path(workspace["source_repo"]))
        for file in changed: owners.check(entry["session_id"], "file:" + file)
        checks["resource_ownership"] = True
    except (ACPError, KeyError, OSError):
        checks["resource_ownership"] = False
    functional_findings = []
    try:
        from acp.consistency.capabilities import FunctionalCapabilities
        functional_findings = FunctionalCapabilities(s, Path(workspace["source_repo"])).protected_removals(
            workspace["base_commit"], source_now)
        checks["functional_preservation"] = not functional_findings
    except (ACPError, KeyError, OSError, ValueError):
        checks["functional_preservation"] = False
    try:
        from acp.consistency.dependencies import DependencyAssessments
        dependency_assessment = DependencyAssessments(s, Path(workspace["source_repo"])).validate_candidate(
            workspace["base_commit"], source_now, target_now, entry["session_id"])
        checks["dependency_governance"] = dependency_assessment["passed"]
    except (ACPError, KeyError, OSError, ValueError):
        dependency_assessment = {"passed": False, "result": "UNVERIFIABLE"}
        checks["dependency_governance"] = False
    try:
        from acp.consistency.generated_artifacts import GeneratedArtifacts
        generated_artifacts = GeneratedArtifacts(s, Path(workspace["source_repo"])).validate_candidate(
            workspace["base_commit"], source_now, target_now, entry["session_id"])
        checks["binary_provenance"] = generated_artifacts["passed"]
    except (ACPError, KeyError, OSError, ValueError):
        generated_artifacts = {"passed": False, "result": "UNVERIFIABLE"}
        checks["binary_provenance"] = False
    try:
        from acp.consistency.architecture import evaluate_candidate as architecture_check
        architecture = architecture_check(Path(workspace["source_repo"]),
                                          workspace["base_commit"], source_now, target_now)
        checks["architecture_fitness"] = architecture["passed"]
    except (ACPError, KeyError, OSError, ValueError):
        architecture = {"passed": False, "result": "UNVERIFIABLE"}
        checks["architecture_fitness"] = False
    semantic_reports = []
    for file in changed:
        def content(oid):
            p = subprocess.run(["git", "show", f"{oid}:{file}"], cwd=repo, capture_output=True)
            return p.stdout.decode(errors="replace") if p.returncode == 0 else ""
        semantic_reports.append({"file": file, **analyze_file(file, content(workspace["base_commit"]),
                                                               content(source_now), content(target_now))})
    checks["semantic"] = all(x["status"] == "COMPATIBLE" for x in semantic_reports)
    configured = policy(repo, target_now)
    integrity_reports = []
    for file in changed:
        def content_at(oid):
            result = subprocess.run(["git", "show", f"{oid}:{file}"], cwd=repo, capture_output=True)
            return result.stdout.decode(errors="replace") if result.returncode == 0 else ""
        integrity_reports.append({"file": file,
                                  **test_integrity_compare(file, content_at(workspace["base_commit"]),
                                                          content_at(source_now))})
    checks["test_integrity"] = all(x["status"] in ("PASS", "NOT_TEST") for x in integrity_reports)
    checks["review"] = (not configured.get("require_review", require_review)) or (bool(entry.get("review_id")) and
                        Reviews(s).verify(entry["review_id"], source_now)["valid"])
    checks["binary_review"] = (generated_artifacts["result"] == "NOT_APPLICABLE" or
                                (bool(entry.get("review_id")) and
                                 Reviews(s).verify(entry["review_id"], source_now)["valid"]))
    if configured.get("require_leases", True):
        lease_checks = []
        for file in changed:
            resource = "file:" + file.casefold()
            try:
                fence = entry.get("fences", {})[resource]
                LeaseManager(s).validate(resource, entry["session_id"], fence)
                lease_checks.append(True)
            except (ACPError, KeyError): lease_checks.append(False)
        checks["leases"] = all(lease_checks)
    else:
        checks["leases"] = True
    if configured.get("require_approval", False):
        try:
            ExecutionGate(s).validate(entry["authorization_id"], entry["actor_agent"],
                                      "merge", entry["target_branch"])
            checks["approval"] = True
        except (ACPError, KeyError, TypeError): checks["approval"] = False
    else:
        checks["approval"] = True
    reports = []
    for report_id in entry.get("tests", []):
        try: reports.append(s.read(f"merge-queues/reports/{report_id}.json"))
        except ACPError: reports.append({})
    checks["test_evidence"] = all(any(r.get("source_oid") == source_now and r.get("policy_sha256") == configured["_sha256"] and r.get("passed") is True and
                                      r.get("check_name") == name for r in reports)
                                  for name in configured["required_checks"])
    merge = simulate(repo, target_now, source_now)
    checks["textual_merge"] = merge["clean"]
    checks["fast_forward"] = subprocess.run(["git", "merge-base", "--is-ancestor", target_now, source_now], cwd=repo).returncode == 0
    checks["branch_policy"] = not protected(entry["target_branch"], configured.get("protected_branches"))
    checks["session"] = changeset["session_id"] == entry["session_id"]
    if workspace.get("context_vector_id"):
        try:
            from acp.consistency.vector import ProjectStateVector
            checks["context_vector"] = (ProjectStateVector(s, Path(workspace["source_repo"]))
                                        .compare(workspace["context_vector_id"])["status"] == "CURRENT")
        except (ACPError, KeyError, OSError):
            checks["context_vector"] = False
    if changeset.get("case_id") or entry.get("case_id"):
        try:
            from acp.development_cases.manager import Cases
            cases = Cases(s)
            case = cases.require_member(changeset["case_id"])
            task = s.read(f"tasks/registry/{changeset['task_id']}.json")
            checks["case_scope"] = (entry.get("case_id") == case["case_id"]
                                    and workspace.get("case_id") == case["case_id"]
                                    and task.get("case_id") == case["case_id"]
                                    and case["state"] == "READY_FOR_INTEGRATION"
                                    and cases.approval_valid(case)
                                    and task["state"] in ("VERIFIED", "CLOSED")
                                    and not cases.conflicts(case["case_id"]))
        except (ACPError, KeyError, TypeError):
            checks["case_scope"] = False
    if entry.get("change_id"):
        try:
            from acp.emergency.quality import report as change_report
            change = s.read(f"changes/records/{entry['change_id']}.json")
            checks["emergency_change"] = (change["state"] == "READY_TO_MERGE"
                                          and change.get("candidate_oid") == source_now
                                          and change_report(s, change)["passed"])
        except (ACPError, KeyError, TypeError): checks["emergency_change"] = False
    return {"passed": all(checks.values()), "checks": checks, "changed_files": changed,
            "functional_preservation": functional_findings,
            "dependency_assessment": dependency_assessment,
            "generated_artifacts": generated_artifacts,
            "architecture_fitness": architecture,
            "semantic": semantic_reports, "test_integrity": integrity_reports,
            "source_oid": source_now, "target_oid": target_now, "merge": merge}
