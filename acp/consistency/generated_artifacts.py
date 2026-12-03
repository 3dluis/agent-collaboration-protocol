"""Candidate-bound binary provenance for the controlled Git integration path.

Git's binary classification is conservative but incomplete for custom formats.
Projects must additionally declare generated paths through policy in the future.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import uuid
from pathlib import Path

from acp.checkpoints.manager import Checkpoints
from acp.core import audit, identity
from acp.storage import ACPError, Storage, safe_id, utc

SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True)
    if result.returncode: raise ACPError("Git artifact state cannot be verified", 3)
    return result.stdout


def _oid(repo: Path, ref: str) -> str:
    if not isinstance(ref, str) or not ref or ref.startswith("-") or "\0" in ref:
        raise ACPError("invalid Git reference")
    return _git(repo, "rev-parse", "--verify", ref + "^{commit}").decode().strip()


def _path(name: str) -> str:
    if not isinstance(name, str) or not name: raise ACPError("unsafe artifact path", 5)
    path = Path(name)
    if (path.is_absolute() or any(part in ("", ".", "..") for part in path.parts)
            or name.startswith((".git/", ".acp/"))):
        raise ACPError("unsafe artifact path", 5)
    return path.as_posix()


def _blob(repo: Path, oid: str, name: str) -> str:
    name = _path(name)
    ls = subprocess.run(["git", "ls-tree", oid, "--", name], cwd=repo,
                        capture_output=True, text=True)
    if ls.returncode: raise ACPError("candidate tree cannot be inspected", 3)
    if not ls.stdout: return "DELETED"
    mode = ls.stdout.split()[0]
    if mode not in ("100644", "100755"):
        raise ACPError("artifact is not a regular Git blob", 5)
    return hashlib.sha256(_git(repo, "show", f"{oid}:{name}")).hexdigest()


def binary_files(repo: Path, base: str, source: str) -> dict[str, dict[str, str]]:
    """Find Git-classified binary changes, including rename source and target."""
    base, source = _oid(repo, base), _oid(repo, source)
    raw = _git(repo, "diff", "--numstat", "--no-renames", "-z", base, source, "--")
    result = {}
    for row in filter(None, raw.split(b"\0")):
        try:
            added, removed, name = row.split(b"\t", 2)
            path = _path(name.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ACPError("invalid Git binary diff path", 5) from exc
        if added == removed == b"-":
            result[path] = {"before": _blob(repo, base, path),
                            "after": _blob(repo, source, path)}
    return result


class GeneratedArtifacts:
    def __init__(self, s: Storage, repo: Path):
        self.s, self.repo = s, Path(repo).resolve()
        root = _git(self.repo, "rev-parse", "--show-toplevel").decode().strip()
        if Path(root).resolve() != self.repo:
            raise ACPError("generated artifacts require Git root", 5)

    def record(self, session_id: str, base: str, source: str, target: str,
               *, generator: str, generator_version: str, owner: str,
               parameters_sha256: str, sources: list[str],
               checkpoint_id: str | None = None) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in (
                "STALE", "OFFLINE", "DISCONNECTED", "TERMINATED", "QUARANTINED"):
            raise ACPError("artifact session invalid", 5)
        if (any(not isinstance(v, str) or not v.strip() or len(v) > 200
                for v in (generator, generator_version, owner))
                or not isinstance(parameters_sha256, str)
                or not SHA256.fullmatch(parameters_sha256)):
            raise ACPError("invalid generator provenance")
        if (not isinstance(sources, list) or len(sources) > 100
                or any(not isinstance(x, str) for x in sources)
                or len(set(sources)) != len(sources)):
            raise ACPError("invalid generator sources")
        base_oid, source_oid, target_oid = (_oid(self.repo, x) for x in (base, source, target))
        files = binary_files(self.repo, base_oid, source_oid)
        if not files or any(item["after"] == "DELETED" for item in files.values()):
            raise ACPError("binary candidate missing or deleted", 3)
        source_hashes = {}
        for name in sources:
            path = _path(name)
            source_hashes[path] = _blob(self.repo, source_oid, path)
            if source_hashes[path] == "DELETED": raise ACPError("generator source missing", 3)
        if any(item["before"] != "DELETED" for item in files.values()):
            if not checkpoint_id: raise ACPError("prior binary checkpoint required", 5)
            checkpoint = self.s.read(f"checkpoints/{safe_id(checkpoint_id)}.json")
            if (checkpoint.get("session_id") != session_id or checkpoint.get("head") != base_oid
                    or not Checkpoints(self.s).verify(checkpoint_id)["valid"]):
                raise ACPError("binary checkpoint invalid or unrelated", 5)
        record = {"schema_version": 1, "record_id": str(uuid.uuid4()),
                  "session_id": session_id, "principal": identity(),
                  "base_oid": base_oid, "source_oid": source_oid, "target_oid": target_oid,
                  "files": files, "generator": generator, "generator_version": generator_version,
                  "owner": owner, "parameters_sha256": parameters_sha256,
                  "sources": source_hashes, "checkpoint_id": checkpoint_id,
                  "created_at": utc()}
        record["integrity_sha256"] = hashlib.sha256(json.dumps(
            record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with self.s.guard("generated-artifacts"):
            self.s.publish(f"consistency/generated-artifacts/{record['record_id']}.json", record)
        audit(self.s, session["agent_id"], "generated.artifact.record", "ok",
              record_id=record["record_id"])
        return record

    def validate_candidate(self, base: str, source: str, target: str, session_id: str) -> dict:
        base_oid, source_oid, target_oid = (_oid(self.repo, x) for x in (base, source, target))
        files = binary_files(self.repo, base_oid, source_oid)
        if not files: return {"passed": True, "result": "NOT_APPLICABLE", "files": {}}
        matches = [item for item in self.s.list("consistency/generated-artifacts")
                   if item.get("base_oid") == base_oid and item.get("source_oid") == source_oid
                   and item.get("target_oid") == target_oid and item.get("session_id") == session_id
                   and item.get("files") == files]
        for item in sorted(matches, key=lambda x: x["created_at"], reverse=True):
            try:
                raw = {k: v for k, v in item.items() if k != "integrity_sha256"}
                expected = hashlib.sha256(json.dumps(raw, sort_keys=True,
                    separators=(",", ":")).encode()).hexdigest()
                if item.get("integrity_sha256") != expected: continue
                if not SHA256.fullmatch(item["parameters_sha256"]): continue
                if any(_blob(self.repo, source_oid, name) != value
                       for name, value in item["sources"].items()): continue
                if any(value["before"] != "DELETED" for value in files.values()):
                    checkpoint = self.s.read(f"checkpoints/{safe_id(item['checkpoint_id'])}.json")
                    if (checkpoint.get("session_id") != session_id or checkpoint.get("head") != base_oid
                            or not Checkpoints(self.s).verify(item["checkpoint_id"])["valid"]):
                        continue
            except (ACPError, KeyError, TypeError, ValueError):
                continue
            return {"passed": True, "result": "ALLOW", "files": files,
                    "record_id": item["record_id"]}
        return {"passed": False, "result": "REQUIRE_REVIEW", "files": files,
                "reason": "candidate-bound binary provenance or checkpoint missing"}
