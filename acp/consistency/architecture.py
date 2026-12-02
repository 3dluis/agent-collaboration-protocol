"""Target-pinned Python import fitness rules for candidate Git commits."""
from __future__ import annotations

import ast
import fnmatch
import json
from pathlib import Path
import re
import subprocess

from acp.storage import ACPError

RULE_PATH = ".ai/architecture/rules.json"
_MODULE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")


def _git(repo: Path, *args: str, binary: bool = False):
    process = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=not binary)
    if process.returncode: raise ACPError("architecture candidate Git data unavailable", 3)
    return process.stdout


def _oid(repo: Path, ref: str) -> str:
    if not isinstance(ref, str) or not ref or ref.startswith("-") or "\0" in ref:
        raise ACPError("invalid architecture commit reference", 3)
    return _git(repo, "rev-parse", "--verify", ref + "^{commit}").strip()


def _rules(repo: Path, target_oid: str) -> tuple[list[dict], bool]:
    tree = _git(repo, "ls-tree", "-r", "--name-only", "-z", target_oid, "--", RULE_PATH,
                binary=True)
    if RULE_PATH.encode() not in tree.split(b"\0"):
        return [], False
    process = subprocess.run(["git", "show", f"{target_oid}:{RULE_PATH}"], cwd=repo,
                             capture_output=True)
    if process.returncode: raise ACPError("architecture rules cannot be read", 5)
    if len(process.stdout) > 1024 * 1024: raise ACPError("architecture rules too large", 5)
    try: document = json.loads(process.stdout)
    except (ValueError, UnicodeError) as exc: raise ACPError("invalid architecture rules", 5) from exc
    if (not isinstance(document, dict) or set(document) != {"apiVersion", "kind", "rules"}
            or document["apiVersion"] != "acp.cirp/v1" or document["kind"] != "ArchitectureFitness"
            or not isinstance(document["rules"], list)):
        raise ACPError("invalid architecture rule contract", 5)
    ids = set()
    for rule in document["rules"]:
        if (not isinstance(rule, dict) or set(rule) != {"id", "source_glob", "forbidden_imports"}
                or not isinstance(rule["id"], str) or not rule["id"]
                or not isinstance(rule["source_glob"], str) or not rule["source_glob"]
                or not isinstance(rule["forbidden_imports"], list) or not rule["forbidden_imports"]
                or any(not isinstance(m, str) or not _MODULE.fullmatch(m)
                       for m in rule["forbidden_imports"])):
            raise ACPError("invalid architecture fitness rule", 5)
        if rule["id"] in ids: raise ACPError("duplicate architecture fitness rule", 5)
        ids.add(rule["id"])
    return document["rules"], True


def _imports(source: bytes, path: str) -> list[tuple[str, int]]:
    try: tree = ast.parse(source.decode("utf-8"), filename=path)
    except (SyntaxError, UnicodeError) as exc: raise ACPError("Python source cannot be analyzed", 5) from exc
    imports = []
    package = Path(path).parent.parts
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                if node.level > len(package):
                    raise ACPError("relative import escapes package", 5)
                base = ".".join((*package[:len(package) - node.level + 1],
                                 *(node.module.split(".") if node.module else ())))
            else:
                base = node.module or ""
            if base: imports.append((base, node.lineno))
            imports.extend((base + "." + alias.name, node.lineno)
                           for alias in node.names if base and alias.name != "*")
    return imports


def evaluate_candidate(repo: Path, base: str, source: str, target: str) -> dict:
    repo = Path(repo).resolve()
    root = _git(repo, "rev-parse", "--show-toplevel").strip()
    if Path(root).resolve() != repo: raise ACPError("architecture check requires Git root", 5)
    base_oid, source_oid, target_oid = (_oid(repo, ref) for ref in (base, source, target))
    raw = _git(repo, "diff", "--name-only", "--no-renames", "-z", base_oid, source_oid,
               "--", binary=True)
    changed = [part.decode("utf-8") for part in raw.split(b"\0") if part]
    if RULE_PATH in changed:
        return {"passed": False, "result": "REQUIRE_APPROVAL", "reason": "architecture rules changed",
                "violations": [], "unverifiable": [], "checked_files": []}
    rules, configured = _rules(repo, target_oid)
    if not configured:
        return {"passed": True, "result": "NOT_APPLICABLE", "reason": "no architecture rules at target",
                "violations": [], "unverifiable": [], "checked_files": []}
    violations, unverifiable, checked = [], [], []
    for path in changed:
        if not path.endswith(".py"): continue
        applicable = [rule for rule in rules if fnmatch.fnmatchcase(path, rule["source_glob"])]
        if not applicable: continue
        show = subprocess.run(["git", "show", f"{source_oid}:{path}"], cwd=repo,
                              capture_output=True)
        if show.returncode:
            # Deletions are addressed by functional preservation and ownership.
            continue
        checked.append(path)
        try: imports = _imports(show.stdout, path)
        except ACPError as exc:
            unverifiable.append({"file": path, "reason": str(exc)})
            continue
        for rule in applicable:
            for module, line in imports:
                if any(module == denied or module.startswith(denied + ".")
                       for denied in rule["forbidden_imports"]):
                    violations.append({"rule_id": rule["id"], "file": path,
                                       "line": line, "import": module})
    passed = not violations and not unverifiable
    return {"passed": passed, "result": "ALLOW" if passed else
            ("DENY" if violations else "UNVERIFIABLE"), "violations": violations,
            "unverifiable": unverifiable, "checked_files": checked,
            "target_oid": target_oid, "source_oid": source_oid}
