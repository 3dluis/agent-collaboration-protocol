"""Non-destructive, resumable project bootstrap."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid
import yaml

from acp.core import identity
from acp.storage import ACPError, Storage, digest, utc

PROFILES = ("standalone", "collaborative", "enterprise", "strict", "custom")
AI_DIRS = ("resources", "guardrails", "governance", "capabilities", "ownership",
           "agents", "skills", "tools", "commands",
           "workflows", "hooks", "mcp", "evals")

def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ACPError("duplicate bootstrap config key")
        result[key] = value
    return result

class _UniqueLoader(yaml.SafeLoader):
    pass

def _unique_yaml(loader, node):
    return _unique_pairs(loader.construct_pairs(node, deep=True))

_UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_yaml)

def read_config(filename: str) -> dict:
    """Read a bounded bootstrap declaration; never execute project content."""
    path = Path(filename).absolute()
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ACPError("bootstrap config missing, symlinked, or too large", 5)
    try:
        content = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            config = json.loads(content, object_pairs_hook=_unique_pairs)
        elif path.suffix.lower() in (".yaml", ".yml"):
            config = yaml.load(content, Loader=_UniqueLoader)
        else:
            raise ACPError("bootstrap config must be JSON or YAML")
    except (UnicodeError, ValueError, OSError, yaml.YAMLError) as exc:
        raise ACPError("invalid bootstrap config") from exc
    if not isinstance(config, dict) or set(config) - {"apiVersion", "kind", "profile", "project", "target_branch", "acp_home"}:
        raise ACPError("unknown bootstrap config field")
    if config.get("apiVersion", "acp.project/v1") != "acp.project/v1" or config.get("kind", "ACPProject") != "ACPProject":
        raise ACPError("unsupported bootstrap config version or kind")
    if "profile" in config and config["profile"] not in PROFILES:
        raise ACPError("invalid bootstrap profile")
    for key in ("project", "target_branch", "acp_home"):
        if key in config and (not isinstance(config[key], str) or not config[key].strip()):
            raise ACPError("invalid bootstrap " + key)
    if "acp_home" in config and not Path(config["acp_home"]).is_absolute():
        raise ACPError("bootstrap acp_home must be absolute")
    return config

def _git(repo: Path, *args: str) -> str:
    p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    if p.returncode: raise ACPError(p.stderr.strip() or "Git discovery failed", 3)
    return p.stdout.strip()

def discover(repo: Path | None = None) -> dict:
    here = Path(repo or Path.cwd())
    root = Path(_git(here, "rev-parse", "--show-toplevel")).resolve()
    status = _git(root, "status", "--porcelain=v1", "-z")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
    branch = _git(root, "branch", "--show-current")
    present = {name: (root / name).exists() for name in
               ("AGENTS.md", "CLAUDE.md", ".github/copilot-instructions.md", ".claude/settings.json",
                "openspec", "pytest.ini", "pyproject.toml", "package.json", "pom.xml", "build.gradle",
                "playwright.config.ts", ".github/workflows", ".ai", ".acp")}
    return {"repo": str(root), "branch": branch or None,
            "head": head.stdout.strip() if head.returncode == 0 else None,
            "dirty": bool(status), "status_sha256": hashlib.sha256(status.encode()).hexdigest(),
            "status_entries": len([x for x in status.split("\0") if x]), "present": present,
            "principal": identity(), "at": utc()}

def _exclusive_json(path: Path, doc: dict) -> bool:
    if path.is_symlink(): raise ACPError("symlinked bootstrap target", 5)
    for parent in path.parents:
        if parent.is_symlink(): raise ACPError("symlinked bootstrap parent", 5)
    if path.exists(): return False
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(doc, sort_keys=True, indent=2).encode() + b"\n"
    fd, tmp = tempfile.mkstemp(prefix=".acp-init-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        try: os.link(tmp, path)
        except FileExistsError: return False
        return True
    finally:
        Path(tmp).unlink(missing_ok=True)

def _replace_json(path: Path, doc: dict) -> None:
    if path.is_symlink(): raise ACPError("symlinked bootstrap target", 5)
    raw = json.dumps(doc, sort_keys=True, indent=2).encode() + b"\n"
    fd, tmp = tempfile.mkstemp(prefix=".acp-upgrade-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw); handle.flush(); os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally: Path(tmp).unlink(missing_ok=True)

def initialize(s: Storage, *, profile: str = "standalone", dry_run: bool = False,
               adopt_existing: bool = False, repair: bool = False, upgrade: bool = False,
               project: str | None = None, target_branch: str | None = None) -> dict:
    if profile not in PROFILES: raise ACPError("invalid bootstrap profile")
    inventory = discover()
    repo = Path(inventory["repo"])
    target = target_branch or inventory["branch"]
    if not target: raise ACPError("target branch must be specified for detached HEAD", 5)
    _git(repo, "check-ref-format", "--branch", target)
    config_path = repo / "config/acp/project.json"
    if config_path.exists():
        existing = json.loads(config_path.read_text())
        if project and existing.get("project") != project: raise ACPError("existing project identity differs", 5)
        if target_branch and existing.get("target_branch") != target_branch:
            raise ACPError("target branch change requires administrative decision", 5)
        if existing.get("profile") != profile and profile != "standalone":
            raise ACPError("existing bootstrap profile differs", 5)
        target = existing.get("target_branch", target)
    plan = {"profile": profile, "project": project or repo.name, "target_branch": target,
            "acp_home": str(s.root), "repo": str(repo), "inventory": inventory,
            "new_config": not config_path.exists(),
            "missing_ai_dirs": [x for x in AI_DIRS if not (repo / ".ai" / x).exists()],
            "existing_agent_config": {k: v for k, v in inventory["present"].items()
                                      if k in ("AGENTS.md", "CLAUDE.md", ".github/copilot-instructions.md") and v}}
    if dry_run: return {"dry_run": True, **plan}
    s.init()
    with s.guard("project-bootstrap"):
        run_id = str(uuid.uuid4())
        snap = {"snapshot_id": run_id, "inventory": inventory, "inventory_hash": digest(inventory),
                "note": "metadata snapshot only; no content backup"}
        s.publish(f"snapshots/{run_id}.json", snap)
        created = []
        for name in AI_DIRS:
            directory = repo / ".ai" / name
            if directory.is_symlink(): raise ACPError("symlinked .ai directory", 5)
            if not directory.exists(): directory.mkdir(parents=True); created.append(str(directory))
        if _exclusive_json(config_path, {"version": 1, "project": project or repo.name,
                                         "profile": profile, "target_branch": target,
                                         "acp_home_hint": str(s.root), "created_at": utc()}):
            created.append(str(config_path))
        from acp.guardrails import catalog
        guardrail_path = repo / ".ai/guardrails/catalog.json"
        if _exclusive_json(guardrail_path, {"apiVersion": "acp.ai/v1", "kind": "GuardrailCatalog",
                                            "version": "1.0.0", "guardrails": catalog()}):
            created.append(str(guardrail_path))
        elif upgrade:
            current = json.loads(guardrail_path.read_text())
            if current.get("kind") != "GuardrailCatalog" or not isinstance(current.get("guardrails"), list):
                raise ACPError("existing guardrail catalog invalid", 5)
            seen = {x["id"] for x in current["guardrails"]}
            missing = [x for x in catalog() if x["id"] not in seen]
            if missing:
                current["guardrails"].extend(missing)
                _replace_json(guardrail_path, current)
        from acp.guardrail_registry import materialize, coverage, drift
        materialized = materialize(repo / ".ai/guardrails", upgrade=upgrade)
        matrix = coverage(repo / ".ai/guardrails")
        s.replace("guardrails/coverage/latest.json", {"declared": matrix["declared"],
                    "registered": matrix["registered"], "validator_available": matrix["validator_available"],
                    "invalid": matrix["invalid"], "at": utc()})
        report = {"run_id": run_id, "state": "COMPLETED", "profile": profile,
                  "project": project or repo.name, "target_branch": target,
                  "inventory_hash": digest(inventory), "created": created,
                  "preserved_existing": list(plan["existing_agent_config"]),
                  "repair": repair, "upgrade": upgrade, "adopt_existing": adopt_existing, "at": utc()}
        report["guardrails"] = {"declared": matrix["declared"], "registered": matrix["registered"],
                                "validators": matrix["validator_available"],
                                "manifests_created": len(materialized["created"]),
                                "manifests_upgraded": len(materialized["upgraded"]),
                                "drift": drift(repo / ".ai/guardrails")["count"]}
        s.publish(f"events/bootstrap-{run_id}.json", {"event_id": "bootstrap-" + run_id,
                                                     "type": "PROJECT_BOOTSTRAPPED", **report})
    return report
