"""Controlled local test execution; supports only detected frameworks."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import uuid

from acp.core import audit, own_agent
from acp.roles.access import authorize
from acp.storage import ACPError, Storage, safe_id, utc
from acp.consistency.environment import capture as environment_capture, compare as environment_compare

def discover(root: Path) -> list[str]:
    found = []
    if list(root.glob("tests/test_*.py")): found.append("unittest")
    if (root / "pytest.ini").exists() or (root / "conftest.py").exists(): found.append("pytest")
    if list(root.glob("playwright.config.*")): found.append("playwright")
    return found

def run(s: Storage, agent_id: str, root: Path, framework: str, selector: str = "", timeout: int = 120,
        task_id: str | None = None) -> dict:
    agent = own_agent(s, agent_id)
    root = root.resolve(strict=True)
    authorize(s, agent["session_id"], "EXECUTE_TEST", root)
    if task_id: s.read(f"tasks/{safe_id(task_id)}.json")
    if framework not in discover(root): raise ACPError("test framework not detected", 3)
    if framework == "unittest":
        if selector: raise ACPError("unittest selector unsupported; use full suite")
        argv = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"]
    elif framework == "pytest":
        if selector and (selector.startswith("-") or Path(selector).is_absolute()
                         or ".." in Path(selector).parts):
            raise ACPError("unsafe pytest selector", 5)
        argv = [sys.executable, "-m", "pytest", selector or "tests", "-q"]
    else:
        raise ACPError("Playwright runner requires project-specific executable policy", 5)
    if timeout < 1 or timeout > 3600: raise ACPError("invalid test timeout")
    git_head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
    commit = git_head.stdout.strip() if git_head.returncode == 0 else None
    environment = environment_capture(root)
    run_id = str(uuid.uuid4())
    try:
        process = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=timeout)
        outcome = "PASSED" if process.returncode == 0 else "FAILED"
        output = (process.stdout + process.stderr)[-65536:]
        code = process.returncode
    except subprocess.TimeoutExpired as exc:
        outcome, code, output = "TIMEOUT", None, str(exc)
    try:
        environment_after = environment_compare(environment, root)
    except (ACPError, OSError, ValueError) as exc:
        environment_after = {"matches": False, "error": str(exc)}
    if not environment_after["matches"] and outcome == "PASSED":
        outcome = "ENVIRONMENT_CHANGED"
    record = {"run_id": run_id, "session_id": agent["session_id"], "agent_id": agent_id,
              "task_id": task_id,
              "commit": commit,
              "framework": framework, "selector": selector, "argv": argv, "root": str(root),
              "outcome": outcome, "exit_code": code, "environment": environment,
              "environment_after": environment_after,
              "output_sha256": hashlib.sha256(output.encode()).hexdigest(),
              "output_bytes": len(output.encode()), "at": utc()}
    s.publish(f"qa/test-runs/{run_id}.json", record)
    audit(s, agent_id, "qa.test.run", outcome, run_id=run_id)
    return record
