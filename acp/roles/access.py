"""Fail-closed role selection and resource checks for ACP-controlled operations."""
import fnmatch
import json
from pathlib import Path

from acp.core import identity
from acp.storage import ACPError, Storage, safe_id

CATALOG = set("BUSINESS_ANALYST PRODUCT_OWNER PROJECT_COORDINATOR SOLUTION_ARCHITECT TECHNICAL_LEAD BACKEND_DEVELOPER FRONTEND_DEVELOPER DATABASE_DEVELOPER FULLSTACK_DEVELOPER QA_ANALYST QA_AUTOMATION_ENGINEER QA_E2E_ENGINEER QA_UNIT_TEST_ENGINEER QA_INTEGRATION_ENGINEER QA_PERFORMANCE_ENGINEER QA_SECURITY_ENGINEER QA_ACCESSIBILITY_ENGINEER QA_LEAD CODE_REVIEWER DEVOPS_ENGINEER RELEASE_MANAGER DOCUMENTATION_ENGINEER AUDITOR".split())
LEGACY = {"developer", "reviewer", "observer", "orchestrator"}
QA = {r for r in CATALOG if r.startswith("QA_")}
PRIVILEGED = {"DELETE", "APPROVE", "CERTIFY", "MERGE", "DEPLOY", "DELEGATE", "ADMINISTER"}

def load_policy() -> dict:
    path = Path(__file__).resolve().parents[2] / "config/acp/roles.json"
    return json.loads(path.read_text())

def select(role: str, principal: str | None = None) -> str:
    principal = principal or identity()
    if role in LEGACY: return role
    policy = load_policy()
    if role not in CATALOG and role not in policy.get("role_permissions", {}):
        raise ACPError("unknown role", 5)
    if role not in policy.get("assignments", {}).get(principal, []):
        raise ACPError("role is not assigned to OS principal", 5)
    return role

def authorize(s: Storage, session_id: str, action: str, root: Path, path: str | None = None) -> dict:
    session = s.read(f"sessions/{safe_id(session_id)}.json")
    if session["principal"] != identity(): raise ACPError("session principal mismatch", 5)
    if session["status"] in ("STALE", "DISCONNECTED", "TERMINATED"):
        raise ACPError("session inactive", 5)
    role = session["role"]
    policy = load_policy()
    if action in PRIVILEGED: raise ACPError("privileged action requires separate authority", 5)
    target = None
    if path is not None:
        base = root.resolve(strict=True)
        candidate = base / path
        resolved = candidate.resolve(strict=False)
        if resolved != base and base not in resolved.parents:
            raise ACPError("resource escapes workspace", 5)
        if candidate.is_symlink() or any(p.is_symlink() for p in candidate.parents if p != base and base in p.parents):
            raise ACPError("symlinked resource denied", 5)
        target = candidate.relative_to(base).as_posix()
    if role in LEGACY:
        if role in ("observer", "reviewer") and action not in ("READ", "REVIEW"):
            raise ACPError("read-only role", 5)
        return {"allowed": True, "role": role, "resource": target}
    allowed = set(policy.get("role_permissions", {}).get(role, []))
    if role in QA and action == "WRITE":
        if target is None: raise ACPError("resource required for QA write", 5)
        if any(fnmatch.fnmatch(target, pattern) for pattern in policy.get("protected", [])):
            raise ACPError("protected resource", 5)
        if not any(fnmatch.fnmatch(target, pattern) for pattern in policy.get("test_paths", [])):
            raise ACPError("QA write outside test resources", 5)
        action = "WRITE_TEST"
    if action not in allowed:
        raise ACPError("role lacks action permission", 5)
    return {"allowed": True, "role": role, "resource": target}
