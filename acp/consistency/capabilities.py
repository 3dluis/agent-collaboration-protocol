"""Versioned software capability declarations and conservative preservation check."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from acp.core import audit, identity
from acp.consistency.vector import _file_hash
from acp.roles.access import authorize
from acp.storage import ACPError, Storage, safe_id, utc

_VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_FIELDS = {"implementation", "contracts", "consumers", "dependencies", "documentation", "tests", "status"}
_STATUS = {"ACTIVE", "DEPRECATED", "RETIRED"}


def _safe_file(root: Path, value: str, *, must_exist: bool) -> Path:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ACPError("invalid capability path")
    path = Path(value)
    if (path.is_absolute() or any(x in ("", ".", "..") for x in path.parts)
            or value.startswith((".git/", ".acp/"))):
        raise ACPError("capability path escapes repository", 5)
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink(): raise ACPError("symlinked capability path", 5)
    if must_exist and not current.is_file(): raise ACPError("capability source missing", 3)
    return current


def validate(doc: dict, root: Path, *, require_sources: bool = True) -> dict:
    if not isinstance(doc, dict) or set(doc) != {"apiVersion", "kind", "metadata", "spec"}:
        raise ACPError("invalid capability envelope")
    if doc["apiVersion"] != "acp.cirp/v1" or doc["kind"] != "FunctionalCapability":
        raise ACPError("invalid capability contract")
    meta, spec = doc["metadata"], doc["spec"]
    if not isinstance(meta, dict) or not isinstance(spec, dict) or set(spec) != _FIELDS:
        raise ACPError("invalid capability metadata or spec")
    if set(meta) != {"id", "name", "description", "version", "owner"}:
        raise ACPError("invalid capability metadata")
    safe_id(meta["id"])
    if not _VERSION.fullmatch(meta["version"]): raise ACPError("invalid capability version")
    if any(not isinstance(meta[x], str) or not meta[x].strip() for x in ("name", "description", "owner")):
        raise ACPError("capability name, description and owner required")
    if spec["status"] not in _STATUS: raise ACPError("invalid capability status")
    for key in _FIELDS - {"status"}:
        if not isinstance(spec[key], list) or not all(isinstance(x, str) and x for x in spec[key]):
            raise ACPError("invalid capability references")
    if not spec["implementation"]: raise ACPError("capability implementation required")
    for key in ("implementation", "documentation", "tests"):
        for name in spec[key]: _safe_file(root, name, must_exist=require_sources and key == "implementation")
    return doc


def _tokens(value: str) -> set[str]:
    return {x for x in re.findall(r"[\w]+", value.casefold()) if len(x) > 2}


class FunctionalCapabilities:
    def __init__(self, s: Storage, repo: Path):
        self.s, self.repo = s, Path(repo).resolve()
        git = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=self.repo,
                             capture_output=True, text=True)
        if git.returncode or Path(git.stdout.strip()).resolve() != self.repo:
            raise ACPError("capability registry requires Git root", 5)

    def _path(self, capability_id: str) -> Path:
        return _safe_file(self.repo, f".ai/capabilities/{safe_id(capability_id)}.json", must_exist=False)

    def register(self, session_id: str, doc: dict) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in (
                "STALE", "OFFLINE", "TERMINATED", "QUARANTINED"):
            raise ACPError("capability session not authorized", 5)
        validate(doc, self.repo)
        cid = doc["metadata"]["id"]
        path = self._path(cid)
        authorize(self.s, session_id, "CREATE", self.repo, path.relative_to(self.repo).as_posix())
        with self.s.guard("functional-capabilities"):
            existing = self.s.list("consistency/capabilities")
            if path.exists() or any(x["capability_id"] == cid for x in existing):
                raise ACPError("capability identifier already registered", 3)
            name = doc["metadata"]["name"].casefold()
            if any(x["name"].casefold() == name for x in existing):
                raise ACPError("exact capability name already registered", 3)
            sample = _tokens(doc["metadata"]["name"] + " " + doc["metadata"]["description"])
            candidates = []
            for item in existing:
                other = _tokens(item["name"] + " " + item["description"])
                if sample and other and len(sample & other) / len(sample | other) >= 0.5:
                    candidates.append(item["capability_id"])
            sources = {name: _file_hash(self.repo, name) for name in doc["spec"]["implementation"]}
            if any(not re.fullmatch(r"[0-9a-f]{64}", value) for value in sources.values()):
                raise ACPError("capability source cannot be verified", 4)
            raw = json.dumps(doc, sort_keys=True, ensure_ascii=False, indent=2).encode() + b"\n"
            if len(raw) > 1024 * 1024: raise ACPError("capability declaration exceeds 1 MiB")
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".capability-", dir=path.parent)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(raw); handle.flush(); os.fsync(handle.fileno())
                try: os.link(temporary, path)
                except FileExistsError as exc: raise ACPError("capability declaration exists", 3) from exc
            finally: Path(temporary).unlink(missing_ok=True)
            record = {"capability_id": cid, "name": doc["metadata"]["name"],
                      "description": doc["metadata"]["description"],
                      "version": doc["metadata"]["version"], "owner": doc["metadata"]["owner"],
                      "status": doc["spec"]["status"], "implementation": doc["spec"]["implementation"],
                      "consumers": doc["spec"]["consumers"], "contracts": doc["spec"]["contracts"],
                      "declaration_sha256": hashlib.sha256(raw).hexdigest(), "source_sha256": sources,
                      "declared_by": session_id, "created_at": utc(),
                      "possible_equivalents": sorted(candidates)}
            try: self.s.publish(f"consistency/capabilities/{cid}.json", record)
            except Exception:
                # Preserve the declaration for explicit reconciliation; never
                # erase a newly created user-visible resource on an ambiguous write.
                raise
        audit(self.s, session["agent_id"], "capability.register", "ok", capability_id=cid)
        return record

    def inspect(self, capability_id: str) -> dict:
        record = self.s.read(f"consistency/capabilities/{safe_id(capability_id)}.json")
        raw = self._path(capability_id).read_bytes()
        if hashlib.sha256(raw).hexdigest() != record["declaration_sha256"]:
            raise ACPError("capability declaration changed", 5)
        validate(json.loads(raw), self.repo, require_sources=False)
        drift = []
        for name, expected in record["source_sha256"].items():
            try: observed = _file_hash(self.repo, name)
            except ACPError: observed = "MISSING"
            if observed != expected: drift.append(name)
        return {**record, "source_drift": sorted(drift), "declaration": json.loads(raw)}

    def list(self) -> list[dict]:
        return self.s.list("consistency/capabilities")

    def protected_removals(self, base: str, candidate: str) -> list[dict]:
        for oid in (base, candidate):
            result = subprocess.run(["git", "rev-parse", "--verify", oid + "^{commit}"],
                                    cwd=self.repo, capture_output=True, text=True)
            if result.returncode: raise ACPError("invalid comparison commit", 3)
        result = subprocess.run(["git", "diff", "--name-status", "-z", "--diff-filter=DR",
                                 base, candidate, "--"], cwd=self.repo, capture_output=True)
        if result.returncode: raise ACPError("cannot compare capability removals", 3)
        parts = [x.decode(errors="strict") for x in result.stdout.split(b"\0") if x]
        removed = []
        at = 0
        while at < len(parts):
            code = parts[at]; at += 1
            if not code or code[0] not in "DR" or at >= len(parts):
                raise ACPError("invalid Git name-status output", 3)
            old = parts[at]; at += 1
            if code[0] == "R":
                if at >= len(parts): raise ACPError("incomplete Git rename output", 3)
                at += 1
            removed.append(old)
        findings = []
        for item in self.list():
            verified = self.inspect(item["capability_id"])
            overlap = sorted(set(verified["implementation"]) & set(removed))
            if overlap:
                findings.append({"capability_id": verified["capability_id"], "files": overlap,
                                 "consumers": verified["consumers"], "contracts": verified["contracts"],
                                 "result": "REQUIRE_REVIEW"})
        return findings
