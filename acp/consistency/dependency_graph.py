"""Versioned project dependency snapshot with explicit coverage limits."""
from __future__ import annotations

from collections import deque
from pathlib import Path
import re
import subprocess
import uuid

from acp.dependencies.graph import python_imports
from acp.storage import ACPError, Storage, digest, safe_id, utc

KINDS = {"case", "task", "file", "dir", "module", "class", "method", "contract",
         "api", "db", "migration", "infrastructure", "ai", "test", "document",
         "version", "external"}
_NODE = re.compile(r"^([a-z]+):([^\x00-\x1f]+)$")


def node(value: str) -> str:
    if not isinstance(value, str) or len(value) > 512:
        raise ACPError("invalid dependency node")
    match = _NODE.fullmatch(value)
    if not match or match[1] not in KINDS:
        raise ACPError("unsupported dependency node")
    if match[1] in ("file", "dir"):
        path = Path(match[2])
        if (path.is_absolute() or any(part in ("", ".", "..") for part in path.parts)
                or match[2].startswith((".git/", ".acp/"))):
            raise ACPError("invalid dependency path")
    return value


class GlobalDependencyGraph:
    def __init__(self, s: Storage, repo: Path):
        self.s, self.repo = s, Path(repo).resolve()
        git = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=self.repo,
                             capture_output=True, text=True)
        if git.returncode or Path(git.stdout.strip()).resolve() != self.repo:
            raise ACPError("dependency graph requires Git repository root", 5)

    def _python_edges(self) -> tuple[list[dict], list[str]]:
        files = subprocess.run(["git", "ls-files", "-z", "--", "*.py"], cwd=self.repo,
                               capture_output=True)
        if files.returncode: raise ACPError("cannot list Python modules", 3)
        paths = [x.decode() for x in files.stdout.split(b"\0") if x]
        if len(paths) > 5000: raise ACPError("Python dependency scan limit exceeded", 4)
        modules = {}
        for path in paths:
            normalized = node("file:" + path)[5:]
            module = str(Path(normalized).with_suffix("")).replace("/", ".")
            modules[module] = normalized
            if module.startswith("src."): modules[module[4:]] = normalized
        edges, unverified = [], []
        for path in paths:
            source = self.repo / path
            current = self.repo
            symlinked = False
            for part in Path(path).parts:
                current = current / part
                if current.is_symlink(): symlinked = True; break
            if symlinked or not source.is_file() or source.stat().st_size > 1024 * 1024:
                unverified.append(path); continue
            try: imports = python_imports(source.read_text(encoding="utf-8"))
            except (ACPError, UnicodeError, OSError):
                unverified.append(path); continue
            for imported in imports:
                target = modules.get(imported)
                if target and target != path:
                    edges.append({"consumer": "file:" + path, "dependency": "file:" + target,
                                  "origin": "PYTHON_STATIC"})
        return edges, sorted(unverified)

    def build(self, declarations: list[dict] | None = None) -> dict:
        declarations = declarations or []
        if not isinstance(declarations, list) or len(declarations) > 10000:
            raise ACPError("invalid dependency declarations")
        edges, unverified = self._python_edges()
        for item in declarations:
            if not isinstance(item, dict) or set(item) != {"consumer", "dependency"}:
                raise ACPError("invalid dependency declaration")
            edges.append({"consumer": node(item["consumer"]),
                          "dependency": node(item["dependency"]), "origin": "DECLARED"})
        unique = {(x["consumer"], x["dependency"], x["origin"]) for x in edges}
        edges = [{"consumer": a, "dependency": b, "origin": c} for a, b, c in sorted(unique)]
        record = {"schema_version": 1, "graph_id": str(uuid.uuid4()), "repo": str(self.repo),
                  "edges": edges, "unverified_files": unverified,
                  "coverage": ["DECLARED", "PYTHON_STATIC"],
                  "limitations": ["dynamic imports", "external consumers", "non-Python static analysis"],
                  "sha256": digest({"edges": edges, "unverified_files": unverified}),
                  "created_at": utc()}
        self.s.publish(f"consistency/dependency-graphs/{record['graph_id']}.json", record)
        return record

    def impact(self, graph_id: str, resource: str, *, transitive: bool = True) -> dict:
        resource = node(resource)
        record = self.s.read(f"consistency/dependency-graphs/{safe_id(graph_id)}.json")
        if record["repo"] != str(self.repo) or record["sha256"] != digest({
                "edges": record["edges"], "unverified_files": record["unverified_files"]}):
            raise ACPError("dependency snapshot integrity failed", 5)
        reverse = {}
        for edge in record["edges"]:
            reverse.setdefault(edge["dependency"], set()).add(edge["consumer"])
        direct = sorted(reverse.get(resource, set()))
        seen = {resource}
        pending = deque((name, 1) for name in direct)
        affected = []
        while pending:
            name, depth = pending.popleft()
            if name in seen: continue
            seen.add(name)
            affected.append({"resource": name, "depth": depth})
            if transitive:
                pending.extend((other, depth + 1) for other in sorted(reverse.get(name, set())))
        return {"graph_id": graph_id, "resource": resource, "direct": direct,
                "affected": affected, "coverage": record["coverage"],
                "unverified_files": record["unverified_files"],
                "limitations": record["limitations"]}
