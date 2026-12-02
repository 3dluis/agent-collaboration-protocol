"""Validated declarations in Git with operational indexes in ACP_HOME."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

from acp.core import audit, event, own_agent
from acp.storage import ACPError, Storage, digest, safe_id, utc

KINDS = set("Agent Subagent AgentTeam Skill Tool Command MCPServer MCPMethod Prompt Workflow Hook Rule Guardrail Model KnowledgeBase Dataset Evaluation AgentHarness Policy ProviderAdapter ResourceTemplate".split())
RISKY = {"Tool", "Command", "MCPServer", "MCPMethod", "Hook", "Guardrail", "Policy", "ProviderAdapter", "Model"}
SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[A-Za-z0-9.-]+)?$")

def validate_manifest(doc: dict) -> dict:
    if not isinstance(doc, dict) or set(doc) != {"apiVersion", "kind", "metadata", "spec"}:
        raise ACPError("invalid AI resource envelope")
    if doc["apiVersion"] != "acp.ai/v1" or doc["kind"] not in KINDS:
        raise ACPError("unknown AI resource contract")
    meta, spec = doc["metadata"], doc["spec"]
    if not isinstance(meta, dict) or not isinstance(spec, dict): raise ACPError("invalid metadata/spec")
    rid = safe_id(meta.get("id", ""))
    if not SEMVER.fullmatch(meta.get("version", "")):
        raise ACPError("invalid semantic version")
    if not isinstance(meta.get("name"), str) or not meta["name"].strip(): raise ACPError("name required")
    deps = spec.get("dependencies", [])
    if not isinstance(deps, list) or not all(isinstance(x, str) and safe_id(x) for x in deps):
        raise ACPError("invalid dependencies")
    if rid in deps: raise ACPError("self dependency")
    if doc["kind"] in {"Tool", "Command"} and ("entrypoint" not in spec or "permissions" not in spec):
        raise ACPError("executable resource requires entrypoint and permissions")
    if doc["kind"] == "MCPMethod" and ("server" not in spec or "inputSchema" not in spec):
        raise ACPError("MCP method contract incomplete")
    return doc

def repo_root(path: Path | None = None) -> Path:
    import subprocess
    result = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=path or Path.cwd(),
                            capture_output=True, text=True)
    if result.returncode: raise ACPError("AI resources require a Git repository", 3)
    return Path(result.stdout.strip()).resolve()

class AIResources:
    def __init__(self, s: Storage, repo: Path | None = None):
        self.s, self.repo = s, repo_root(repo)

    def propose(self, actor: str, document: dict) -> dict:
        agent = own_agent(self.s, actor)
        doc = validate_manifest(document)
        rid = doc["metadata"]["id"]
        from acp.roles.access import authorize
        authorize(self.s, agent["session_id"], "CREATE", self.repo,
                  f".ai/resources/{doc['kind']}/{rid}.json")
        with self.s.guard("ai-registry"):
            if any(x.get("resource_id") == rid for x in self.s.list("ai/registry")):
                raise ACPError("AI resource identifier already reserved", 3)
            duplicates = [x["resource_id"] for x in self.s.list("ai/registry")
                          if x["kind"] == doc["kind"] and x["name"].casefold() == doc["metadata"]["name"].casefold()]
            if duplicates: raise ACPError("equivalent AI resource name: " + ",".join(duplicates), 3)
            for dep in doc["spec"].get("dependencies", []):
                self.s.read(f"ai/registry/{safe_id(dep)}.json")
            path = self.repo / ".ai" / "resources" / doc["kind"] / (rid + ".json")
            if path.is_symlink() or any(p.is_symlink() for p in path.parents if self.repo in p.parents):
                raise ACPError("symlinked AI resource path", 5)
            path.parent.mkdir(parents=True, exist_ok=True)
            raw = json.dumps(doc, sort_keys=True, ensure_ascii=False, indent=2).encode() + b"\n"
            if len(raw) > 1024 * 1024: raise ACPError("AI resource exceeds 1 MiB")
            fd, tmp = tempfile.mkstemp(prefix=".ai-", dir=path.parent)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(raw); handle.flush(); os.fsync(handle.fileno())
                os.link(tmp, path)
            except FileExistsError as exc:
                raise ACPError("AI resource file already exists", 3) from exc
            finally:
                Path(tmp).unlink(missing_ok=True)
            record = {"resource_id": rid, "kind": doc["kind"], "name": doc["metadata"]["name"],
                      "version": doc["metadata"]["version"], "path": str(path),
                      "sha256": hashlib.sha256(raw).hexdigest(), "dependencies": doc["spec"].get("dependencies", []),
                      "author_principal": agent["os_identity"], "author_session": agent["session_id"],
                      "state": "PROPOSED", "risk": "HIGH" if doc["kind"] in RISKY else "MEDIUM",
                      "created_at": utc(), "revision": 0}
            self.s.publish(f"ai/registry/{rid}.json", record)
        audit(self.s, actor, "ai.resource.propose", "ok", resource_id=rid)
        return record

    def inspect(self, resource_id: str) -> dict:
        resource_id = safe_id(resource_id)
        record = self.s.read(f"ai/registry/{resource_id}.json")
        if record.get("kind") not in KINDS or record.get("resource_id") != resource_id:
            raise ACPError("AI resource registry entry invalid", 5)
        path = Path(record["path"])
        expected = self.repo / ".ai" / "resources" / record["kind"] / (resource_id + ".json")
        if path != expected or path.is_symlink() or path.resolve() != expected:
            raise ACPError("AI resource declaration path changed", 5)
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != record["sha256"]:
            raise ACPError("AI resource declaration changed", 3)
        declaration = validate_manifest(json.loads(raw))
        if (declaration["metadata"]["id"] != resource_id
                or declaration["metadata"]["version"] != record["version"]
                or declaration["kind"] != record["kind"]):
            raise ACPError("AI resource declaration differs from index", 5)
        return {**record, "declaration": declaration}

    def list(self, *, kind: str | None = None, name: str | None = None, state: str | None = None) -> list[dict]:
        return [x for x in self.s.list("ai/registry") if (kind is None or x["kind"] == kind)
                and (name is None or name.casefold() in x["name"].casefold())
                and (state is None or x["state"] == state)]

    def dependencies(self, resource_id: str) -> list[dict]:
        record = self.inspect(resource_id)
        seen, active = set(), set()
        result = []
        def visit(rid):
            if rid in active: raise ACPError("AI dependency cycle", 3)
            if rid in seen: return
            active.add(rid)
            item = self.inspect(rid)
            for dep in item["dependencies"]: visit(dep)
            active.remove(rid); seen.add(rid)
            result.append({"id": rid, "sha256": item["sha256"], "version": item["version"]})
        for dep in record["dependencies"]: visit(dep)
        return result

    def publish(self, resource_id: str, actor: str, authorization_id: str) -> dict:
        agent = own_agent(self.s, actor)
        record = self.inspect(resource_id)
        if record["author_principal"] != agent["os_identity"]:
            raise ACPError("publisher differs from author", 5)
        from acp.execution.gate import ExecutionGate
        authorization = ExecutionGate(self.s).validate(authorization_id, actor, "ai.publish", resource_id)
        artifact = self.s.read(f"artifacts/registry/{safe_id(authorization['artifact_id'])}.json")
        approved = {str(Path(artifact["root"]).resolve() / file["path"]): file["sha256"]
                    for file in artifact["manifest"]["files"]}
        if approved.get(str(Path(record["path"]).resolve())) != record["sha256"]:
            raise ACPError("approval does not cover AI resource declaration", 5)
        with self.s.guard("ai-registry"):
            current = self.inspect(resource_id)
            if current["state"] not in ("PROPOSED", "APPROVED"):
                raise ACPError("AI resource cannot be published", 3)
            result = self.s.mutate(f"ai/registry/{safe_id(resource_id)}.json",
                                   lambda x: {**x, "state": "PUBLISHED", "published_at": utc()})
        audit(self.s, actor, "ai.resource.publish", "ok", resource_id=resource_id)
        return result

    def revoke(self, resource_id: str, actor: str, authorization_id: str,
               reason: str) -> dict:
        own_agent(self.s, actor)
        if not isinstance(reason, str) or not reason.strip():
            raise ACPError("AI resource revocation reason required")
        from acp.execution.gate import ExecutionGate
        ExecutionGate(self.s).validate(authorization_id, actor, "ai.revoke", resource_id)
        with self.s.guard("ai-registry"):
            current = self.inspect(resource_id)
            if current["state"] not in ("PUBLISHED", "ACTIVE"):
                raise ACPError("AI resource is not active for revocation", 3)
            result = self.s.mutate(f"ai/registry/{safe_id(resource_id)}.json",
                                   lambda x: {**x, "state": "REVOKED", "revoked_at": utc(),
                                              "revocation_reason": reason,
                                              "revocation_authorization_id": authorization_id})
            rid = str(uuid.uuid4())
            self.s.publish(f"ai/revocations/{rid}.json", {
                "revocation_id": rid, "resource_id": resource_id,
                "version": result["version"], "sha256": result["sha256"],
                "authorization_id": authorization_id, "actor": actor,
                "reason": reason, "at": utc()})
        event(self.s, "AI_RESOURCE_REVOKED", resource_id=resource_id)
        audit(self.s, actor, "ai.resource.revoke", "ok", resource_id=resource_id)
        return result
