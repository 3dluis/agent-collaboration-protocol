"""Persistent DevelopmentCase registry and conservative membership checks."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import uuid

from acp.core import audit, event, identity, own_agent
from acp.storage import ACPError, Storage, digest, safe_id, utc

STATES = {"DRAFT", "REQUIREMENTS_ANALYSIS", "PLANNING", "PENDING_APPROVAL", "APPROVED",
          "READY", "IN_PROGRESS", "WAITING_DEPENDENCY", "BLOCKED", "UNDER_REVIEW",
          "QA_IN_PROGRESS", "CORRECTION_REQUIRED", "QA_CERTIFIED", "READY_FOR_INTEGRATION",
          "INTEGRATED", "RELEASED", "CLOSED", "SUSPENDED", "CANCELLED", "RECOVERY_REQUIRED"}
TRANSITIONS = {"DRAFT": {"REQUIREMENTS_ANALYSIS", "CANCELLED"},
               "REQUIREMENTS_ANALYSIS": {"PLANNING", "CANCELLED"},
               "PLANNING": {"PENDING_APPROVAL", "CANCELLED"},
               "PENDING_APPROVAL": {"APPROVED", "PLANNING", "CANCELLED"},
               "APPROVED": {"READY", "CANCELLED"},
               "READY": {"IN_PROGRESS", "WAITING_DEPENDENCY", "CANCELLED"},
               "WAITING_DEPENDENCY": {"READY", "CANCELLED"},
               "IN_PROGRESS": {"BLOCKED", "UNDER_REVIEW", "SUSPENDED", "RECOVERY_REQUIRED"},
               "BLOCKED": {"IN_PROGRESS", "SUSPENDED", "CANCELLED"},
               "UNDER_REVIEW": {"CORRECTION_REQUIRED", "QA_IN_PROGRESS", "CANCELLED"},
               "QA_IN_PROGRESS": {"CORRECTION_REQUIRED", "QA_CERTIFIED", "CANCELLED"},
               "CORRECTION_REQUIRED": {"IN_PROGRESS", "CANCELLED"},
               "QA_CERTIFIED": {"READY_FOR_INTEGRATION", "CANCELLED"},
               "READY_FOR_INTEGRATION": {"INTEGRATED", "CANCELLED"},
               "INTEGRATED": {"RELEASED"}, "RELEASED": {"CLOSED"},
               "SUSPENDED": {"IN_PROGRESS", "RECOVERY_REQUIRED", "CANCELLED"},
               "RECOVERY_REQUIRED": {"IN_PROGRESS", "CANCELLED"},
               "CLOSED": set(), "CANCELLED": set()}

def _policy() -> tuple[dict, bool]:
    override = os.getenv("ACP_CASE_POLICY")
    path = Path(override) if override else Path(__file__).resolve().parents[2] / "config/acp/development-cases.json"
    if override and (not path.is_absolute() or path.is_symlink()):
        raise ACPError("case policy must be an absolute regular path", 5)
    try: document = json.loads(path.read_text())
    except (OSError, ValueError) as exc: raise ACPError("case policy unavailable or invalid", 5) from exc
    if document.get("version") != 1 or not isinstance(document.get("case_management"), dict):
        raise ACPError("case policy invalid", 5)
    from acp.security.trusted_policy import administrator_owned
    return document["case_management"], bool(override and administrator_owned(path))

class Cases:
    def __init__(self, s: Storage): self.s = s

    @staticmethod
    def scope_hash(record: dict) -> str:
        fields = ("case_id", "project", "name", "description", "requirements", "objectives",
                  "scope", "plan_ref", "openspec_ref", "resources", "risk", "priority",
                  "acceptance_criteria", "deliverables", "tests", "quality_gates",
                  "dependencies", "members", "git_refs", "external_system")
        return digest({key: record.get(key) for key in fields})

    def _revised_scope(self, record: dict) -> dict:
        if record.get("scope_hash") != self.scope_hash(record):
            raise ACPError("case scope integrity changed", 5)
        if record["state"] not in ("DRAFT", "REQUIREMENTS_ANALYSIS", "PLANNING", "PENDING_APPROVAL"):
            raise ACPError("approved case scope requires revision workflow", 5)
        return record

    def read(self, case_id: str) -> dict:
        return self.s.read(f"development-cases/registry/{safe_id(case_id)}.json")

    def create(self, actor: str, name: str, description: str, *, case_id: str | None = None,
               acceptance: str = "", resources: list[str] | None = None,
               details: dict | None = None, declaration_hash: str | None = None) -> dict:
        agent = own_agent(self.s, actor)
        session = self.s.read(f"sessions/{safe_id(agent['session_id'])}.json")
        if not isinstance(name, str) or not isinstance(description, str) or not isinstance(acceptance, str):
            raise ACPError("invalid case text")
        if not name.strip() or not acceptance.strip(): raise ACPError("case name and acceptance required")
        if case_id is not None and not isinstance(case_id, str): raise ACPError("invalid case ID")
        cid = safe_id(case_id or str(uuid.uuid4()))
        from acp.locking.resource_resolver import canonical
        normalized = sorted({canonical(x) for x in (resources or [])})
        details = details or {}
        allowed = {"requirements", "objectives", "scope", "plan_ref", "openspec_ref",
                   "deliverables", "risk", "priority", "tests", "quality_gates", "approval_refs",
                   "git_refs", "external_system"}
        if not isinstance(details, dict) or set(details) - allowed:
            raise ACPError("unknown case declaration field")
        if details.get("risk", "LOW") not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            raise ACPError("invalid case risk")
        if not isinstance(details.get("priority", 5), int) or not 0 <= details.get("priority", 5) <= 9:
            raise ACPError("invalid case priority")
        for key in ("requirements", "objectives", "deliverables", "tests", "quality_gates",
                    "approval_refs", "git_refs"):
            if key in details and (not isinstance(details[key], list) or
                                   not all(isinstance(x, str) for x in details[key])):
                raise ACPError("invalid case declaration list")
        for key in ("scope", "plan_ref", "openspec_ref", "external_system"):
            if key in details and not isinstance(details[key], str):
                raise ACPError("invalid case declaration reference")
        record = {"protocol_version": "1.0", "case_id": cid, "name": name,
                  "description": description, "project": session["project"],
                  "coordinator_principal": identity(), "coordinator_session": session["session_id"],
                  "members": {identity(): {"roles": [session["role"]], "added_at": utc()}},
                  "dependencies": [], "resources": normalized,
                  "acceptance_criteria": acceptance, "tasks": [], "state": "DRAFT",
                  "requirements": details.get("requirements", []),
                  "objectives": details.get("objectives", []), "scope": details.get("scope", ""),
                  "plan_ref": details.get("plan_ref"), "openspec_ref": details.get("openspec_ref"),
                  "deliverables": details.get("deliverables", []),
                  "risk": details.get("risk", "LOW"), "priority": details.get("priority", 5),
                  "tests": details.get("tests", []), "quality_gates": details.get("quality_gates", []),
                  "approval_refs": details.get("approval_refs", []),
                  "git_refs": details.get("git_refs", []),
                  "external_system": details.get("external_system"),
                  "declaration_hash": declaration_hash,
                  "created_at": utc(), "updated_at": utc(), "revision": 0}
        record["scope_hash"] = self.scope_hash(record)
        with self.s.guard("development-case-registry"):
            self.s.publish(f"development-cases/registry/{cid}.json", record)
            self.reconcile_conflicts(locked=True)
        event(self.s, "DEVELOPMENT_CASE_CREATED", case_id=cid, session_id=session["session_id"])
        audit(self.s, actor, "case.create", "ok", case_id=cid)
        return record

    def register(self, actor: str, declaration: dict) -> dict:
        if not isinstance(declaration, dict) or declaration.get("apiVersion") != "acp.dev/v1" or declaration.get("kind") != "DevelopmentCase":
            raise ACPError("invalid DevelopmentCase declaration")
        metadata, spec = declaration.get("metadata"), declaration.get("spec")
        if not isinstance(metadata, dict) or not isinstance(spec, dict):
            raise ACPError("case metadata and spec required")
        if set(metadata) - {"id", "name"} or set(spec) - {"description", "acceptance_criteria", "resources",
                                                    "requirements", "objectives", "scope", "plan_ref",
                                                    "openspec_ref", "deliverables", "risk", "priority",
                                                    "tests", "quality_gates", "approval_refs", "git_refs",
                                                    "external_system"}:
            raise ACPError("unsupported DevelopmentCase declaration field")
        if not isinstance(metadata.get("name"), str) or not isinstance(spec.get("acceptance_criteria"), str):
            raise ACPError("case name and acceptance criteria required")
        if not isinstance(spec.get("resources", []), list) or not all(isinstance(x, str) for x in spec.get("resources", [])):
            raise ACPError("invalid case resources")
        details = {key: value for key, value in spec.items()
                   if key not in {"description", "acceptance_criteria", "resources"}}
        return self.create(actor, metadata["name"], spec.get("description", ""),
                           case_id=metadata.get("id"), acceptance=spec["acceptance_criteria"],
                           resources=spec.get("resources", []), details=details,
                           declaration_hash=digest(declaration))

    def reconcile_conflicts(self, *, locked: bool = False) -> dict:
        """Idempotently derive potential conflicts from canonical case resources."""
        if not locked:
            with self.s.guard("development-case-registry"):
                return self.reconcile_conflicts(locked=True)
        from acp.locking.hierarchy import overlaps as resource_overlaps
        cases = [x for x in self.s.list("development-cases/registry")
                 if x["state"] not in ("CLOSED", "CANCELLED")]
        created = 0
        for index, left in enumerate(cases):
            for right in cases[index + 1:]:
                if left["project"] != right["project"]: continue
                collisions = sorted({a for a in left["resources"] for b in right["resources"]
                                     if resource_overlaps(a, b)} |
                                    {b for a in left["resources"] for b in right["resources"]
                                     if resource_overlaps(a, b)})
                if not collisions: continue
                ids = sorted((left["case_id"], right["case_id"]))
                conflict_id = hashlib.sha256((left["project"] + ":" + ":".join(ids)).encode()).hexdigest()
                record = {"conflict_id": conflict_id, "case_ids": ids, "project": left["project"],
                          "resources": collisions, "state": "POTENTIAL", "created_at": utc()}
                try:
                    self.s.publish(f"development-cases/conflicts/{conflict_id}.json", record)
                except ACPError as exc:
                    if exc.code != 3: raise
                else:
                    created += 1
                    event(self.s, "CASE_RESOURCE_CONFLICT", conflict_id=conflict_id,
                          case_ids=ids, project=left["project"])
                for own, other in ((left, right), (right, left)):
                    principal = own["coordinator_principal"]
                    key = hashlib.sha256(principal.encode()).hexdigest()
                    note_id = hashlib.sha256((conflict_id + ":" + own["case_id"]).encode()).hexdigest()
                    note = {"notification_id": note_id, "recipient_principal": principal,
                            "type": "CASE_RESOURCE_CONFLICT", "case_id": own["case_id"],
                            "other_case_id": other["case_id"], "conflict_id": conflict_id,
                            "at": utc()}
                    try: self.s.publish(f"notifications/{key}/{note_id}.json", note)
                    except ACPError as exc:
                        if exc.code != 3: raise
        return {"created": created, "total": len(self.s.list("development-cases/conflicts"))}

    def conflicts(self, case_id: str) -> list[dict]:
        case = self.require_member(case_id)
        from acp.locking.hierarchy import overlaps as resource_overlaps
        result = []
        for item in self.s.list("development-cases/conflicts"):
            if case_id not in item["case_ids"] or item["state"] == "RESOLVED": continue
            visible = dict(item)
            visible["resources"] = sorted({own for own in case["resources"]
                                            if any(resource_overlaps(own, resource)
                                                   for resource in item["resources"])})
            result.append(visible)
        return result

    def report(self, case_id: str) -> dict:
        case = self.require_member(case_id)
        tasks = [x for x in self.s.list("tasks/registry") if x.get("case_id") == case_id]
        dependencies = []
        for dependency_id in case["dependencies"]:
            dependency = self.read(dependency_id)
            dependencies.append({"case_id": dependency_id, "state": dependency["state"]})
        conflicts = self.conflicts(case_id)
        workspaces = [w for w in self.s.list("workspaces")
                      if w.get("case_id") == case_id and w.get("state") == "ACTIVE"]
        unmet = []
        if any(x["state"] != "CLOSED" for x in dependencies): unmet.append("case_dependencies")
        if any(x["state"] not in ("VERIFIED", "CLOSED") for x in tasks): unmet.append("tasks")
        if conflicts: unmet.append("resource_conflicts")
        if not case.get("plan_ref"): unmet.append("plan")
        if not case.get("approval_authorization_id"): unmet.append("approvals")
        if case.get("scope_hash") != self.scope_hash(case): unmet.append("scope_integrity")
        if workspaces: unmet.append("active_workspaces")
        return {"case_id": case_id, "state": case["state"],
                "tasks": [{"task_id": x["task_id"], "state": x["state"],
                           "owner_principal": x["owner_principal"]} for x in tasks],
                "dependencies": dependencies,
                "conflicts": [{"conflict_id": x["conflict_id"], "state": x["state"]}
                              for x in conflicts],
                "active_workspaces": [w["workspace_id"] for w in workspaces],
                "unmet": unmet, "ready_for_close": not unmet and case["state"] == "RELEASED"}

    def graph(self, case_id: str) -> dict:
        root = self.require_member(case_id)
        nodes = {}
        def visit(record: dict):
            cid = record["case_id"]
            if cid in nodes: return
            nodes[cid] = {"state": record["state"], "dependencies": list(record["dependencies"])}
            for dependency_id in record["dependencies"]:
                dependency = self.read(dependency_id)
                # Nonmembers see only the dependency identifier, not its contents.
                if identity() in dependency["members"]: visit(dependency)
                else: nodes[dependency_id] = {"state": "RESTRICTED", "dependencies": []}
        visit(root)
        return {"case_id": case_id, "nodes": nodes}

    def approval_valid(self, case: dict) -> bool:
        """Recheck the approved plan without transferring the coordinator's token."""
        try:
            from acp.approvals.quorum import evaluate
            from acp.artifacts.integrity import verify
            token = self.s.read(f"execution/authorizations/{safe_id(case['approval_authorization_id'])}.json")
            request = self.s.read(f"approvals/requests/{safe_id(token['request_id'])}.json")
            artifact = self.s.read(f"artifacts/registry/{safe_id(case['plan_ref'])}.json")
            return (case.get("scope_hash") == self.scope_hash(case)
                    and token["state"] == "ACTIVE" and token["operation"] == "case_approve"
                    and token["scope"] == f"case:{case['case_id']}:{case['scope_hash']}"
                    and token["artifact_id"] == case["plan_ref"]
                    and request["state"] == "APPROVED"
                    and request["policy_hash"] == token["policy_hash"]
                    and request["artifact_hash"] == token["artifact_hash"] == artifact["sha256"]
                    and request["artifact_version"] == artifact["version"]
                    and evaluate(request["policy"], request["votes"], request["author_principal"])["satisfied"]
                    and verify(Path(artifact["root"]), artifact["manifest"]))
        except (ACPError, KeyError, TypeError, OSError):
            return False

    def require_member(self, case_id: str, *, role: str | None = None) -> dict:
        case = self.read(case_id)
        member = case["members"].get(identity())
        if not member or (role and role not in member["roles"]):
            raise ACPError("case membership or role missing", 5)
        return case

    def add_member(self, case_id: str, actor: str, principal: str, role: str) -> dict:
        agent = own_agent(self.s, actor)
        session = self.s.read(f"sessions/{safe_id(agent['session_id'])}.json")
        case = self.read(case_id)
        if case["coordinator_principal"] != identity() or case["project"] != session["project"]:
            raise ACPError("case coordinator authority missing", 5)
        if principal != identity():
            policy, trusted = _policy()
            if not policy.get("cross_user_membership") or not trusted:
                raise ACPError("cross-user membership requires administrator policy", 5)
            if not any(g.get("coordinator") == identity() and g.get("member") == principal
                       and g.get("project") == case["project"] and g.get("case_id") == case_id
                       and role in g.get("roles", []) for g in policy.get("membership_grants", [])):
                raise ACPError("cross-user membership grant missing", 5)
        from acp.roles.access import select
        select(role)
        def change(x):
            self._revised_scope(x)
            current = x["members"].get(principal, {"roles": [], "added_at": utc()})
            if role in current["roles"]: return x
            current["roles"].append(role)
            x["members"][principal] = current; x["updated_at"] = utc()
            x["scope_hash"] = self.scope_hash(x)
            if x["state"] == "PENDING_APPROVAL": x["state"] = "PLANNING"
            return x
        updated = self.s.mutate(f"development-cases/registry/{safe_id(case_id)}.json", change)
        event(self.s, "CASE_MEMBER_ADDED", case_id=case_id, principal=principal, role=role)
        return updated

    def add_dependency(self, case_id: str, actor: str, dependency_id: str) -> dict:
        own_agent(self.s, actor)
        case = self.require_member(case_id)
        if case["coordinator_principal"] != identity(): raise ACPError("not case coordinator", 5)
        dependency_id = safe_id(dependency_id)
        if dependency_id == case_id: raise ACPError("case dependency cycle", 5)
        dependency = self.read(dependency_id)
        if dependency["project"] != case["project"]: raise ACPError("case project mismatch", 5)
        def reaches(start: str, target: str, seen: set[str]) -> bool:
            if start == target: return True
            if start in seen: return False
            seen.add(start)
            return any(reaches(x, target, seen) for x in self.read(start)["dependencies"])
        def change(x):
            self._revised_scope(x)
            if reaches(dependency_id, case_id, set()): raise ACPError("case dependency cycle", 5)
            if dependency_id not in x["dependencies"]: x["dependencies"].append(dependency_id)
            x["updated_at"] = utc()
            x["scope_hash"] = self.scope_hash(x)
            if x["state"] == "PENDING_APPROVAL": x["state"] = "PLANNING"
            return x
        with self.s.guard("development-case-dependency-graph"):
            updated = self.s.mutate(f"development-cases/registry/{safe_id(case_id)}.json", change)
        event(self.s, "CASE_DEPENDENCY_ADDED", case_id=case_id, dependency_id=dependency_id)
        return updated

    def expand_resources(self, case_id: str, actor: str, additions: list[str]) -> dict:
        own_agent(self.s, actor)
        case = self.require_member(case_id)
        if case["coordinator_principal"] != identity(): raise ACPError("not case coordinator", 5)
        from acp.locking.resource_resolver import canonical
        if not additions or not all(isinstance(x, str) for x in additions):
            raise ACPError("resources required")
        normalized = {canonical(x) for x in additions}
        with self.s.guard("development-case-registry"):
            latest = self.read(case_id)
            if normalized <= set(latest["resources"]): return latest
            def change(x):
                self._revised_scope(x)
                x["resources"] = sorted(set(x["resources"]) | normalized)
                x["scope_hash"] = self.scope_hash(x)
                if x["state"] == "PENDING_APPROVAL": x["state"] = "PLANNING"
                x["updated_at"] = utc()
                return x
            updated = self.s.mutate(f"development-cases/registry/{safe_id(case_id)}.json", change)
            self.reconcile_conflicts(locked=True)
        event(self.s, "CASE_SCOPE_EXPANDED", case_id=case_id, resources=sorted(normalized))
        audit(self.s, actor, "case.expand_resources", "ok", case_id=case_id)
        return updated

    def transition(self, case_id: str, actor: str, target: str,
                   authorization_id: str | None = None) -> dict:
        own_agent(self.s, actor)
        case = self.require_member(case_id)
        if case["coordinator_principal"] != identity(): raise ACPError("not case coordinator", 5)
        if target not in STATES: raise ACPError("invalid case state")
        def change(x):
            if x.get("scope_hash") != self.scope_hash(x):
                raise ACPError("case scope integrity changed", 5)
            if target not in TRANSITIONS[x["state"]]: raise ACPError("invalid case transition", 3)
            if target == "SUSPENDED" and any(w.get("case_id") == case_id and w.get("state") == "ACTIVE"
                                             for w in self.s.list("workspaces")):
                raise ACPError("active case workspaces require session checkpoints and pause", 5)
            if target == "IN_PROGRESS" and x["state"] in ("SUSPENDED", "RECOVERY_REQUIRED"):
                from acp.execution.gate import ExecutionGate
                if not x.get("approval_authorization_id"):
                    raise ACPError("case approval must be revalidated", 5)
                ExecutionGate(self.s).validate(x["approval_authorization_id"], actor,
                                               "case_approve", f"case:{case_id}:{x['scope_hash']}")
            if target == "APPROVED":
                if not authorization_id or not x.get("plan_ref"):
                    raise ACPError("case plan approval required", 5)
                from acp.execution.gate import ExecutionGate
                scope = f"case:{case_id}:{x['scope_hash']}"
                authorization = ExecutionGate(self.s).validate(authorization_id, actor,
                                                               "case_approve", scope)
                if authorization["artifact_id"] != x["plan_ref"]:
                    raise ACPError("approval is for another case plan", 5)
                x["approval_authorization_id"] = authorization_id
            if target in ("QA_CERTIFIED", "INTEGRATED", "RELEASED", "CLOSED"):
                raise ACPError("protected case transition requires quality and approval integration", 5)
            if target in ("READY", "IN_PROGRESS") and not self.approval_valid(x):
                raise ACPError("case plan approval invalid or expired", 5)
            if target == "READY" and any(self.read(dep)["state"] != "CLOSED" for dep in x["dependencies"]):
                raise ACPError("case dependency incomplete", 3)
            x["state"] = target; x["updated_at"] = utc()
            return x
        updated = self.s.mutate(f"development-cases/registry/{safe_id(case_id)}.json", change)
        event(self.s, "CASE_STATE_CHANGED", case_id=case_id, state=target)
        return updated

    def activate_session(self, case_id: str, session_id: str) -> dict:
        session = self.s.read(f"sessions/{safe_id(session_id)}.json")
        if session["principal"] != identity(): raise ACPError("session principal mismatch", 5)
        case = self.require_member(case_id, role=session["role"])
        if case["project"] != session["project"]: raise ACPError("case project mismatch", 5)
        def change(x):
            active = x.get("active_case_id")
            if active and active != case_id:
                raise ACPError("session already bound to another case", 5)
            x["active_case_id"] = case_id
            x.setdefault("case_ids", [])
            if case_id not in x["case_ids"]: x["case_ids"].append(case_id)
            return x
        return self.s.mutate(f"sessions/{safe_id(session_id)}.json", change)

    def for_session(self, session: dict) -> list[str]:
        return [c["case_id"] for c in self.s.list("development-cases/registry")
                if c["project"] == session["project"] and session["principal"] in c["members"]]

    def overlaps(self, case_id: str) -> list[dict]:
        case = self.require_member(case_id)
        affected = set(case["resources"])
        return [{"case_id": x["case_id"], "resources": sorted(affected & set(x["resources"]))}
                for x in self.s.list("development-cases/registry")
                if x["case_id"] != case_id and x["project"] == case["project"]
                and identity() in x["members"]
                and x["state"] not in ("CLOSED", "CANCELLED") and affected & set(x["resources"])]
