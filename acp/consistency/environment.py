"""Normalized, secret-minimizing environment fingerprints for local QA runs.

Only the approved contract names environment variables. Values are hashed,
never copied into ACP state. Declared external tool/DB/browser versions are
assertions, not observations, and are labelled as such in the fingerprint.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

from acp.consistency.dependencies import NAMES
from acp.storage import ACPError

_GROUPS = {"compilers", "containers", "databases", "browsers", "tools", "configuration"}


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _canonical(data: dict) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode()


def _contract(root: Path) -> tuple[dict, str | None]:
    path = root / ".ai" / "environments" / "default.json"
    if path.is_symlink(): raise ACPError("symlinked environment contract", 5)
    if not path.exists(): return {}, None
    raw = path.read_bytes()
    if len(raw) > 1024 * 1024: raise ACPError("environment contract too large", 5)
    doc = json.loads(raw)
    if (not isinstance(doc, dict) or set(doc) != {"apiVersion", "kind", "spec"}
            or doc["apiVersion"] != "acp.cirp/v1" or doc["kind"] != "EnvironmentContract"
            or not isinstance(doc["spec"], dict)
            or set(doc["spec"]) - (_GROUPS | {"variables"})):
        raise ACPError("invalid environment contract", 5)
    spec = doc["spec"]
    for group in _GROUPS:
        value = spec.get(group, {})
        if not isinstance(value, dict) or any(not isinstance(k, str) or not k or
            not isinstance(v, str) or not v for k, v in value.items()):
            raise ACPError("invalid environment contract group", 5)
    variables = spec.get("variables", [])
    if not isinstance(variables, list) or any(not isinstance(v, str) or
            not v.isidentifier() for v in variables) or len(set(variables)) != len(variables):
        raise ACPError("invalid environment variable allowlist", 5)
    return spec, _digest(raw)


def capture(root: Path) -> dict:
    root = Path(root).resolve(strict=True)
    result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=root,
                            capture_output=True, text=True)
    if result.returncode or Path(result.stdout.strip()).resolve() != root:
        raise ACPError("environment fingerprint requires Git root", 5)
    spec, contract_sha256 = _contract(root)
    dependencies = {}
    for path in root.rglob("*"):
        if not path.is_file() or path.name not in NAMES: continue
        relative = path.relative_to(root)
        if any(part in {".git", ".acp", "node_modules", ".venv"} for part in relative.parts):
            continue
        if path.is_symlink() or any((root / Path(*relative.parts[:i])).is_symlink()
                                    for i in range(1, len(relative.parts))):
            raise ACPError("symlinked dependency file in environment", 5)
        dependencies[relative.as_posix()] = _digest(path.read_bytes())
    git = subprocess.run(["git", "--version"], capture_output=True, text=True)
    if git.returncode: raise ACPError("Git runtime unavailable", 5)
    observed = {"os": {"system": platform.system(), "release": platform.release(),
                       "machine": platform.machine()},
                "python": {"implementation": platform.python_implementation(),
                           "version": platform.python_version(),
                           "executable": str(Path(sys.executable).resolve())},
                "git": git.stdout.strip(), "dependencies": dependencies,
                "variables_sha256": {name: _digest(os.environ[name].encode()) if name in os.environ else None
                                     for name in spec.get("variables", [])}}
    details = {"schema_version": 1, "observed": observed,
               "declared_external": {name: spec.get(name, {}) for name in sorted(_GROUPS)},
               "contract_sha256": contract_sha256}
    return {"sha256": _digest(_canonical(details)), **details}


def compare(expected: dict, root: Path) -> dict:
    current = capture(root)
    if not isinstance(expected, dict) or expected.get("schema_version") != 1:
        raise ACPError("missing environment fingerprint", 5)
    changed = []
    for key in ("observed", "declared_external", "contract_sha256"):
        if expected.get(key) != current[key]: changed.append(key)
    return {"matches": not changed and expected.get("sha256") == current["sha256"],
            "changed": changed, "expected_sha256": expected.get("sha256"),
            "current_sha256": current["sha256"]}
