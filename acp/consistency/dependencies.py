"""Candidate-bound impact records for dependency manifests and lockfiles.

The registry is deliberately conservative. It records an assessment and exact
Git inputs; it does not claim to scan licenses, vulnerabilities, or transitive
dependencies without a configured analyzer.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import subprocess

from acp.core import audit, identity
from acp.storage import ACPError, Storage, safe_id, utc

NAMES = {"package.json", "package-lock.json", "npm-shrinkwrap.json", "yarn.lock",
         "pnpm-lock.yaml", "pom.xml", "build.gradle", "build.gradle.kts",
         "gradle.lockfile", "requirements.txt", "pyproject.toml", "poetry.lock",
         "uv.lock", "Pipfile.lock", "Cargo.toml", "Cargo.lock", "go.mod", "go.sum",
         "Dockerfile", "Gemfile", "Gemfile.lock", "composer.json", "composer.lock"}


def _git(repo: Path, *args: str, binary: bool = False):
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True,
                            text=not binary)
    if result.returncode: raise ACPError("Git candidate cannot be verified", 3)
    return result.stdout


def _commit(repo: Path, ref: str) -> str:
    if not ref or ref.startswith("-") or "\0" in ref:
        raise ACPError("invalid Git reference", 3)
    return _git(repo, "rev-parse", "--verify", ref + "^{commit}").strip()


def _dependency_path(value: str) -> bool:
    name = Path(value).name
    return name in NAMES or name.startswith("Dockerfile.") or (
        name.startswith("requirements-") and name.endswith(".txt"))


def candidate_files(repo: Path, base: str, source: str) -> dict[str, str]:
    """Return changed protected files with their exact candidate blob hashes."""
    base, source = _commit(repo, base), _commit(repo, source)
    # Disable rename detection so both sides of a rename remain visible.
    raw = _git(repo, "diff", "--name-only", "-z", "--no-renames", base, source, "--", binary=True)
    names = [p.decode("utf-8") for p in raw.split(b"\0") if p]
    result = {}
    for name in names:
        if not _dependency_path(name): continue
        blob = subprocess.run(["git", "show", f"{source}:{name}"], cwd=repo,
                              capture_output=True)
        result[name] = hashlib.sha256(blob.stdout).hexdigest() if blob.returncode == 0 else "DELETED"
    return result


class DependencyAssessments:
    def __init__(self, s: Storage, repo: Path):
        self.s, self.repo = s, Path(repo).resolve()
        root = _git(self.repo, "rev-parse", "--show-toplevel").strip()
        if Path(root).resolve() != self.repo: raise ACPError("assessment requires Git root", 5)

    def record(self, session_id: str, assessment_id: str, base: str, source: str,
               target: str, *, impact: str, compatibility: str, direct: list[str],
               transitive: list[str], licenses: list[str], security: list[str],
               consumers: list[str], environments: list[str], tests: list[str],
               evidence: list[str]) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity() or session["status"] in (
                "STALE", "OFFLINE", "TERMINATED", "QUARANTINED"):
            raise ACPError("assessment session invalid", 5)
        assessment_id = safe_id(assessment_id)
        base_oid, source_oid, target_oid = (_commit(self.repo, x) for x in (base, source, target))
        files = candidate_files(self.repo, base_oid, source_oid)
        if not files: raise ACPError("candidate has no dependency file changes", 3)
        if impact not in {"LOW", "MEDIUM", "HIGH", "CRITICAL", "UNKNOWN"}:
            raise ACPError("invalid dependency impact")
        if compatibility not in {"COMPATIBLE", "BREAKING", "UNKNOWN"}:
            raise ACPError("invalid dependency compatibility")
        fields = (direct, transitive, licenses, security, consumers, environments, tests, evidence)
        if any(not isinstance(x, list) or not all(isinstance(v, str) and v.strip() for v in x)
               for x in fields):
            raise ACPError("invalid dependency assessment fields")
        record = {"schema_version": 1, "assessment_id": assessment_id,
                  "session_id": session_id, "principal": identity(),
                  "base_oid": base_oid, "source_oid": source_oid, "target_oid": target_oid,
                  "files": files, "impact": impact, "compatibility": compatibility,
                  "direct": direct, "transitive": transitive, "licenses": licenses,
                  "security": security, "consumers": consumers,
                  "environments": environments, "tests": tests, "evidence": evidence,
                  "created_at": utc()}
        with self.s.guard("dependency-assessments"):
            self.s.publish(f"consistency/dependency-assessments/{assessment_id}.json", record)
        audit(self.s, session["agent_id"], "dependency.assessment.record", "ok",
              assessment_id=assessment_id)
        return record

    def inspect(self, assessment_id: str) -> dict:
        return self.s.read(f"consistency/dependency-assessments/{safe_id(assessment_id)}.json")

    def validate_candidate(self, base: str, source: str, target: str,
                           session_id: str) -> dict:
        base_oid, source_oid, target_oid = (_commit(self.repo, x) for x in (base, source, target))
        files = candidate_files(self.repo, base_oid, source_oid)
        if not files:
            return {"passed": True, "result": "NOT_APPLICABLE", "files": {}}
        matches = [x for x in self.s.list("consistency/dependency-assessments")
                   if x.get("base_oid") == base_oid and x.get("source_oid") == source_oid
                   and x.get("target_oid") == target_oid and x.get("session_id") == session_id
                   and x.get("files") == files]
        if not matches:
            return {"passed": False, "result": "REQUIRE_REVIEW", "files": files,
                    "reason": "candidate-bound dependency assessment missing"}
        latest = max(matches, key=lambda x: x["created_at"])
        # Unknown/breaking outcomes require separate approval; an assessment
        # alone is never an authorization to promote them.
        passed = latest["impact"] in {"LOW", "MEDIUM"} and latest["compatibility"] == "COMPATIBLE" \
            and bool(latest["evidence"]) and bool(latest["tests"])
        return {"passed": passed, "result": "ALLOW" if passed else "REQUIRE_REVIEW",
                "files": files, "assessment_id": latest["assessment_id"]}
