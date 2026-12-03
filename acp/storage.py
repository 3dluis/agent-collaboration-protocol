"""Atomic files and conservative storage capability checks."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import time
import uuid

from . import VERSION

LAYOUT = (
    "agents/registry", "agents/heartbeats", "agents/capabilities",
    "messages/inbox", "messages/broadcast", "messages/acknowledgments",
    "messages/processing", "messages/archive", "messages/dead-letter",
    "tasks", "locks", "conflicts", "decisions", "context", "reviews",
    "sessions", "events", "audit", "schemas", "snapshots", "tmp",
    "workspaces", "changesets", "merge-queues", "checkpoints", "concurrency",
    "governance/users", "governance/delegations", "governance/authority-matrix",
    "governance/committees", "governance/escalation-rules", "governance/policies",
    "decisions/requests", "decisions/inbox", "decisions/proposals", "decisions/approvals",
    "decisions/rejections", "decisions/resolutions", "decisions/escalations",
    "decisions/revocations", "decisions/archive", "decisions/indexes",
    "governance/risk-policies", "governance/approval-policies", "governance/segregation-of-duties",
    "governance/approval-matrices", "artifacts/registry", "artifacts/manifests",
    "artifacts/versions", "artifacts/indexes", "approvals/requests", "approvals/inbox",
    "approvals/reviews", "approvals/votes", "approvals/quorum", "approvals/resolutions",
    "approvals/invalidations", "approvals/revocations", "approvals/archive",
    "risks/assessments", "risks/classifications", "execution/authorizations",
    "execution/blocked", "execution/history",
    "roles", "permissions", "skill-registry", "capabilities", "qa/test-plans", "qa/test-cases",
    "qa/test-runs", "qa/test-suites", "qa/coverage", "qa/evidence", "qa/certifications",
    "qa/integrity", "defects", "traceability", "environments", "test-data", "handoffs",
    "quality-gates", "definitions/ready", "definitions/done",
    "ai/registry", "ai/proposals", "ai/evaluations", "ai/publications", "ai/revocations",
    "git/branch-assignments", "git/operations", "git/state", "git/incidents", "git/quarantine",
    "recovery", "backups", "integrity",
    "changes/records", "changes/preemptions", "changes/deferred-checks", "changes/post-reviews",
    "changes/propagation", "changes/break-glass",
    "changes/incidents",
    "messages/records", "messages/routes", "messages/states", "messages/cursors",
    "presence/users", "presence/sessions", "presence/runtimes", "presence/heartbeats",
    "presence/availability", "presence/capabilities", "presence/capacity",
    "presence/subscriptions", "presence/indexes", "incidents/session-failures",
    "sessions/recovery", "notifications", "tasks/recovery-required",
    "watchers/sessions", "watchers/incidents",
    "tasks/registry", "tasks/assignments", "tasks/delegations", "tasks/acceptance",
    "tasks/mailboxes/users", "tasks/mailboxes/sessions", "tasks/mailboxes/roles",
    "tasks/mailboxes/teams", "tasks/claims", "tasks/dependencies", "tasks/progress",
    "tasks/results", "tasks/handoffs", "tasks/recovery", "tasks/indexes",
    "plans/dispatch", "plans/dependency-graphs", "plans/consolidated-results", "supervision",
    "instructions/registry", "instructions/status", "instructions/directives",
    "instructions/assignments", "instructions/inbox/users", "instructions/inbox/sessions",
    "instructions/inbox/roles", "instructions/inbox/teams", "instructions/acknowledgments",
    "instructions/effective", "instructions/compliance", "instructions/conflicts",
    "instructions/revisions", "instructions/revocations", "instructions/escalations",
    "instructions/indexes", "instructions/archive",
    "guardrails/evaluations", "guardrails/exceptions", "guardrails/incidents",
    "guardrails/coverage", "guardrails/drift",
    "development-cases/registry", "development-cases/memberships",
    "development-cases/assignments", "development-cases/dependencies",
    "development-cases/conflicts", "development-cases/progress",
    "development-cases/integration", "development-cases/recovery",
    "development-cases/reports", "development-cases/indexes",
    "cross-case-dependencies", "cross-case-communication",
    "consistency/vectors", "consistency/incidents", "consistency/namespaces",
    "consistency/external-operations",
    "consistency/policy-epochs",
    "consistency/dependency-graphs",
    "consistency/capabilities",
    "consistency/ownership",
    "consistency/database-changes",
    "consistency/dependency-assessments",
    "consistency/plan-ledgers",
    "consistency/ai-pins",
    "consistency/interpretations", "consistency/semantic-conflicts",
    "consistency/generated-artifacts",
)

class ACPError(Exception):
    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def utc() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def timestamp() -> float:
    return time.time()


def digest(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def safe_id(value: str) -> str:
    if not value or len(value) > 128 or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in value):
        raise ACPError("invalid identifier")
    return value


def root_path() -> Path:
    explicit = os.getenv("ACP_HOME")
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            raise ACPError("ACP_HOME must be absolute")
        return p.resolve()
    git = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
    if git.returncode:
        raise ACPError("set an absolute ACP_HOME outside a Git repository")
    return Path(git.stdout.strip()).resolve().parent / ".acp"


def _no_symlink(path: Path, root: Path) -> None:
    if path != root and root not in path.parents:
        raise ACPError("path outside ACP_HOME")
    cur = root
    if cur.is_symlink():
        raise ACPError("symlinked ACP_HOME")
    for part in path.relative_to(root).parts:
        cur = cur / part
        if cur.is_symlink():
            raise ACPError("symlink in ACP path")


class Storage:
    def __init__(self, root: Path | None = None):
        self.root = (root or root_path()).absolute()
        if self.root.is_symlink():
            raise ACPError("symlinked ACP_HOME")

    def path(self, relative: str) -> Path:
        if Path(relative).is_absolute() or any(part in ("", ".", "..") for part in Path(relative).parts):
            raise ACPError("invalid ACP relative path")
        p = self.root / relative
        _no_symlink(p, self.root)
        return p

    def init(self) -> dict:
        group = os.getenv("ACP_SHARED_GID")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if group is not None and os.name == "nt":
            raise ACPError("ACP_SHARED_GID is unavailable on Windows")
        if group is not None:
            gid = int(group)
            os.chown(self.root, -1, gid)
            os.chmod(self.root, 0o2770)
        else:
            os.chmod(self.root, 0o700)
        for part in LAYOUT:
            directory = self.path(part)
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if group is not None:
                os.chown(directory, -1, gid)
                os.chmod(directory, 0o2770)
        report = self.doctor()
        if not report["safe_writes"]:
            raise ACPError("storage lacks required atomic primitives: " + ", ".join(report["problems"]), 4)
        return report

    def doctor(self) -> dict:
        problems = []
        if not self.root.exists():
            return {"root": str(self.root), "safe_writes": False, "problems": ["not initialized"]}
        if self.root.is_symlink():
            problems.append("symlinked root")
        group = os.getenv("ACP_SHARED_GID")
        if group is None and self.root.stat().st_mode & 0o077:
            problems.append("root accessible to group/other")
        if group is not None and (self.root.stat().st_gid != int(group) or self.root.stat().st_mode & 0o007):
            problems.append("shared root has wrong group or other permissions")
        fs = "unknown"
        if platform.system() == "Linux":
            try:
                fs = subprocess.check_output(["stat", "-f", "-c", "%T", str(self.root)], text=True).strip()
            except Exception:
                pass
        elif platform.system() == "Darwin":
            try:
                mounts = subprocess.check_output(["mount"], text=True).splitlines()
                choices = []
                for line in mounts:
                    match = __import__("re").search(r" on (.+?) \(([^,]+)", line)
                    if match and (str(self.root) == match.group(1) or str(self.root).startswith(match.group(1).rstrip("/") + "/")):
                        choices.append((len(match.group(1)), match.group(2)))
                fs = max(choices)[1] if choices else "unknown"
            except Exception:
                pass
        if fs == "unknown":
            problems.append("filesystem type could not be verified")
        if any(x in fs.lower() for x in ("nfs", "smb", "cifs", "fuse")):
            problems.append(f"unverified network filesystem: {fs}")
        probe = self.path("tmp")
        probe.mkdir(exist_ok=True)
        name = uuid.uuid4().hex
        a, b = probe / (name + ".a"), probe / (name + ".b")
        try:
            a.write_bytes(b"probe")
            os.link(a, b)
            try:
                os.link(a, b)
                problems.append("exclusive link failed")
            except FileExistsError:
                pass
            if b.read_bytes() != b"probe":
                problems.append("link contents mismatch")
            with self.guard("doctor-probe"):
                pass
        except (OSError, ACPError) as exc:
            problems.append(f"primitive failure: {exc}")
        finally:
            a.unlink(missing_ok=True)
            b.unlink(missing_ok=True)
        return {"root": str(self.root), "filesystem": fs, "platform": platform.system(), "safe_writes": not problems, "problems": problems}

    @contextlib.contextmanager
    def guard(self, key: str):
        safe_id(key)
        lockdir = self.path("tmp/guards")
        lockdir.mkdir(parents=True, exist_ok=True)
        if os.getenv("ACP_SHARED_GID") is not None:
            os.chmod(lockdir, 0o2770)
        path = lockdir / (key + ".lock")
        with open(path, "a+b") as f:
            if os.getenv("ACP_SHARED_GID") is not None:
                os.chmod(path, 0o660)
            if os.name == "nt":
                import msvcrt
                f.write(b"0")
                f.flush()
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    def _write_temp(self, obj: object) -> Path:
        raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        if len(raw) > 1024 * 1024:
            raise ACPError("document exceeds 1 MiB")
        fd, name = tempfile.mkstemp(prefix="acp-", dir=self.path("tmp"))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            if os.getenv("ACP_SHARED_GID") is not None:
                os.chmod(name, 0o660)
            return Path(name)
        except Exception:
            Path(name).unlink(missing_ok=True)
            raise

    def publish(self, relative: str, obj: object) -> Path:
        dest = self.path(relative)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if os.getenv("ACP_SHARED_GID") is not None:
            os.chmod(dest.parent, 0o2770)
        tmp = self._write_temp(obj)
        try:
            os.link(tmp, dest)
            self._sync_dir(dest.parent)
        except FileExistsError:
            raise ACPError("document already exists", 3)
        finally:
            tmp.unlink(missing_ok=True)
        return dest

    def replace(self, relative: str, obj: object) -> Path:
        dest = self.path(relative)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if os.getenv("ACP_SHARED_GID") is not None:
            os.chmod(dest.parent, 0o2770)
        tmp = self._write_temp(obj)
        try:
            os.replace(tmp, dest)
            self._sync_dir(dest.parent)
        finally:
            tmp.unlink(missing_ok=True)
        return dest

    @staticmethod
    def _sync_dir(path: Path) -> None:
        if os.name != "nt":
            fd = os.open(path, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def read(self, relative: str) -> dict:
        path = self.path(relative)
        if not path.exists():
            raise ACPError("document not found", 3)
        if path.stat().st_size > 1024 * 1024:
            raise ACPError("document exceeds 1 MiB")
        try:
            return json.loads(path.read_text())
        except (ValueError, UnicodeError) as exc:
            raise ACPError(f"malformed document: {exc}") from exc

    def mutate(self, relative: str, change, *, create: dict | None = None) -> dict:
        key = hashlib.sha256(relative.encode()).hexdigest()[:32]
        with self.guard(key):
            try:
                old = self.read(relative)
            except ACPError as exc:
                if exc.code != 3 or create is None:
                    raise
                old = create
            new = change(dict(old))
            new["revision"] = old.get("revision", 0) + 1
            self.replace(relative, new)
            return new

    def list(self, relative: str) -> list[dict]:
        base = self.path(relative)
        if not base.exists():
            return []
        result = []
        for p in sorted(base.glob("*.json")):
            try:
                result.append(self.read(str(p.relative_to(self.root))))
            except ACPError:
                continue
        return result

    def recover_tmp(self, older_than: int = 3600) -> int:
        count = 0
        for p in self.path("tmp").glob("acp-*"):
            if timestamp() - p.stat().st_mtime > older_than:
                p.unlink(missing_ok=True)
                count += 1
        return count
