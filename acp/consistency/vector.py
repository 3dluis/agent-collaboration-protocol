"""Immutable observed state vector; revalidation is required at protected writes."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import subprocess
import uuid

from acp.storage import ACPError, Storage, digest, safe_id, utc

_POLICY_ROOTS = ("config/acp/", ".ai/guardrails/", ".ai/governance/")
_DECLARATIVE_ROOTS = (".ai/", "openspec/", "schemas/", "docs/adr/", "plans/")
_MAX_FILE = 32 * 1024 * 1024
_STATE_SOURCES = {"state:ai_resources": ("ai/registry", "ai/revocations"),
                  "state:qa_certifications": ("qa/certifications",),
                  "state:decisions": ("decisions/resolutions", "decisions/revocations"),
                  "state:environments": ("environments",)}


def _git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True)
    if result.returncode: raise ACPError("Git state vector discovery failed", 3)
    return result.stdout


def _relative(name: str) -> str:
    path = Path(name)
    if (not name or path.is_absolute() or any(part in ("", ".", "..") for part in path.parts)
            or name.startswith((".git/", ".acp/"))):
        raise ACPError("invalid state vector file path")
    return path.as_posix()


def _file_hash(repo: Path, name: str) -> str:
    name = _relative(name)
    path = repo / name
    current = repo
    for part in Path(name).parts:
        current = current / part
        if current.is_symlink(): return "SYMLINK"
    try:
        before = path.lstat()
    except FileNotFoundError:
        return "MISSING"
    if not stat.S_ISREG(before.st_mode): return "UNSUPPORTED"
    if before.st_size > _MAX_FILE: return "TOO_LARGE"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise ACPError("file changed during state snapshot", 3)
            hasher = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(chunk)
    except OSError as exc:
        raise ACPError("file unavailable during state snapshot", 3) from exc
    after = path.lstat()
    if (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size) != (
            after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size):
        raise ACPError("file changed during state snapshot", 3)
    return hasher.hexdigest()


class ProjectStateVector:
    def __init__(self, s: Storage, repo: Path):
        self.s = s
        self.repo = Path(repo).resolve()
        root = Path(_git(self.repo, "rev-parse", "--show-toplevel").decode().strip()).resolve()
        if root != self.repo: raise ACPError("state vector repo must be Git root", 5)

    def _entries(self, dependencies: list[str]) -> dict[str, str]:
        before = _git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads").decode()
        refs = {}
        for line in before.splitlines():
            name, oid = line.split(" ", 1)
            refs["git:" + name] = oid
        tracked = [x.decode() for x in _git(self.repo, "ls-files", "-z").split(b"\0") if x]
        names = {_relative(x) for x in tracked if not x.startswith((".git/", ".acp/"))}
        for root_name in _DECLARATIVE_ROOTS + ("config/acp/",):
            root = self.repo / root_name
            if root.is_dir() and not root.is_symlink():
                for path in root.rglob("*"):
                    if path.is_file() or path.is_symlink():
                        names.add(_relative(path.relative_to(self.repo).as_posix()))
        for key in dependencies:
            if key.startswith("file:"): names.add(_relative(key[5:]))
            elif key.startswith("dir:"):
                folder = self.repo / _relative(key[4:])
                if folder.is_symlink(): raise ACPError("symlinked state vector directory", 4)
                if folder.is_dir():
                    for path in folder.rglob("*"):
                        if path.is_file() or path.is_symlink():
                            names.add(_relative(path.relative_to(self.repo).as_posix()))
            elif key.startswith("git:refs/heads/"):
                _git(self.repo, "check-ref-format", key[4:])
            elif key not in ("policy:core", "policy:authority", *_STATE_SOURCES):
                raise ACPError("unsupported state vector dependency")
        if len(names) > 50000: raise ACPError("state vector file limit exceeded", 4)
        files = {"file:" + name: _file_hash(self.repo, name) for name in sorted(names)}
        if any(value in ("SYMLINK", "TOO_LARGE", "UNSUPPORTED")
               for name, value in files.items()
               if any(name[5:].startswith(root) for root in _POLICY_ROOTS)):
            raise ACPError("project policy input cannot be verified", 4)
        after = _git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads").decode()
        if before != after: raise ACPError("Git refs changed during state snapshot", 3)
        entries = {**refs, **files}
        for key in dependencies:
            if key.startswith("dir:"):
                prefix = _relative(key[4:]).rstrip("/") + "/"
                entries[key] = digest({k: v for k, v in files.items() if k[5:].startswith(prefix)})
        entries["policy:core"] = digest({k: v for k, v in files.items()
                                          if any(k[5:].startswith(root) for root in _POLICY_ROOTS)})
        entries["policy:authority"] = digest({k: v for k, v in files.items()
                                               if k[5:].startswith((".ai/governance/", "config/acp/governance"))})
        authority_records = {name: sorted(digest(item) for item in self.s.list(name))
                             for name in ("governance/delegations", "governance/authority-matrix",
                                          "roles", "permissions")}
        entries["policy:authority"] = digest({"files": entries["policy:authority"],
                                               "operational": authority_records})
        for key, folders in _STATE_SOURCES.items():
            entries[key] = digest({name: sorted(digest(item) for item in self.s.list(name))
                                   for name in folders})
        for key in dependencies:
            entries.setdefault(key, "MISSING")
            if entries[key] in ("SYMLINK", "TOO_LARGE", "UNSUPPORTED"):
                raise ACPError("state vector dependency cannot be verified", 4)
        return entries

    def capture(self, *, dependencies: list[str]) -> dict:
        if not isinstance(dependencies, list) or len(dependencies) > 512 or len(set(dependencies)) != len(dependencies):
            raise ACPError("invalid state vector dependencies")
        observed = self._entries(dependencies)
        entries = {key: observed[key] for key in sorted(dependencies)}
        record = {"protocol_version": "1.0", "vector_id": str(uuid.uuid4()),
                  "repo": str(self.repo), "entries": entries,
                  "dependencies": sorted(dependencies), "sha256": digest(entries),
                  "project_sha256": digest(observed),
                  "observed_at": utc()}
        self.s.publish(f"consistency/vectors/{record['vector_id']}.json", record)
        return record

    def compare(self, vector_id: str) -> dict:
        saved = self.s.read(f"consistency/vectors/{safe_id(vector_id)}.json")
        if saved["repo"] != str(self.repo) or digest(saved["entries"]) != saved["sha256"]:
            raise ACPError("state vector integrity or repository mismatch", 5)
        observed = self._entries(saved["dependencies"])
        now = {key: observed[key] for key in sorted(saved["dependencies"])}
        changed = sorted(key for key in set(saved["entries"]) | set(now)
                         if saved["entries"].get(key, "MISSING") != now.get(key, "MISSING"))
        affected = sorted(set(changed) & set(saved["dependencies"]))
        return {"vector_id": vector_id, "status": "INVALIDATED" if affected else "CURRENT",
                "affected": affected, "changed": changed,
                "project_changed": (saved.get("project_sha256", saved["sha256"]) != digest(observed)),
                "current_sha256": digest(now), "observed_at": utc()}
