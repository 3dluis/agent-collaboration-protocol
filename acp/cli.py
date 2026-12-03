"""JSON-first ACP command line interface."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .core import (Conflicts, Context, GitCoordinator, Locks, Messenger, Registry,
                   Reviews, Tasks, audit, identity)
from .identity.os_identity import resolve as os_resolve
from .identity.session_resolver import resolve as session_resolve
from .sessions import checkpoint, lifecycle, recovery
from .storage import ACPError, Storage, root_path, safe_id, utc

def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="acp")
    p.add_argument("--json", action="store_true", help="structured JSON output (default for all commands)")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("init", "doctor", "status", "dashboard", "whoami", "watch", "preflight"):
        sub.add_parser(name)
    pf = sub.choices["preflight"]
    pf.add_argument("--session", required=True)
    pf.add_argument("--operation", required=True)
    pf.add_argument("--workspace"); pf.add_argument("--task")
    pf.add_argument("--changeset"); pf.add_argument("--queue")
    pf.add_argument("--fence", action="append", help="RESOURCE=TOKEN")
    ns = sub.add_parser("namespace").add_subparsers(dest="action", required=True)
    for name in ("reserve", "inspect", "use", "release"):
        item = ns.add_parser(name); item.add_argument("namespace"); item.add_argument("identifier")
        if name != "inspect": item.add_argument("--session", required=True)
        if name in ("use", "release"): item.add_argument("--fence", type=int, required=True)
    ns.choices["reserve"].add_argument("--task"); ns.choices["reserve"].add_argument("--case")
    ns.choices["reserve"].add_argument("--ttl", type=int, default=3600)
    ns.choices["use"].add_argument("--reference", required=True)
    ep = sub.add_parser("policy-epoch").add_subparsers(dest="action", required=True)
    ep.add_parser("current").add_argument("--repo")
    ev = ep.add_parser("validate")
    ev.add_argument("epoch", type=int)
    ev.add_argument("--sha256")
    ev.add_argument("--repo")
    pl = sub.add_parser("plan-ledger").add_subparsers(dest="action", required=True)
    plr = pl.add_parser("register"); plr.add_argument("case_id")
    plr.add_argument("--session", required=True); plr.add_argument("--manifest", required=True)
    for name in ("inspect", "status"):
        item = pl.add_parser(name); item.add_argument("case_id")
        if name == "status": item.add_argument("--session", required=True)
    for name in ("implemented", "verify"):
        item = pl.add_parser(name); item.add_argument("case_id"); item.add_argument("step_id")
        item.add_argument("--session", required=True)
    arch = sub.add_parser("architecture").add_subparsers(dest="action", required=True)
    arch_check = arch.add_parser("check")
    for arg in ("base", "source", "target"):
        arch_check.add_argument(arg)
    arch_check.add_argument("--repo")
    cp = sub.add_parser("control-plane").add_subparsers(dest="action", required=True)
    cp.add_parser("status")
    dg = sub.add_parser("dependency-graph").add_subparsers(dest="action", required=True)
    build_graph = dg.add_parser("build")
    build_graph.add_argument("--repo")
    build_graph.add_argument("--declarations", help="JSON file with consumer/dependency edges")
    impact_graph = dg.add_parser("impact")
    impact_graph.add_argument("graph_id"); impact_graph.add_argument("resource")
    impact_graph.add_argument("--repo"); impact_graph.add_argument("--direct-only", action="store_true")
    cap = sub.add_parser("capability").add_subparsers(dest="action", required=True)
    cap_register = cap.add_parser("register")
    cap_register.add_argument("--session", required=True)
    cap_register.add_argument("--manifest", required=True)
    cap_register.add_argument("--repo")
    cap_list = cap.add_parser("list"); cap_list.add_argument("--repo")
    cap_inspect = cap.add_parser("inspect")
    cap_inspect.add_argument("capability_id"); cap_inspect.add_argument("--repo")
    sem = sub.add_parser("semantic-alignment").add_subparsers(dest="action", required=True)
    sem_submit = sem.add_parser("submit")
    sem_submit.add_argument("scope_id"); sem_submit.add_argument("--session", required=True)
    sem_submit.add_argument("--requirements-sha256", required=True)
    sem_submit.add_argument("--manifest", required=True)
    sem_submit.add_argument("--case")
    for name in ("compare", "reconcile"):
        sem_compare = sem.add_parser(name)
        sem_compare.add_argument("scope_id"); sem_compare.add_argument("--session", required=True)
        sem_compare.add_argument("--case")
    cap_assess = cap.add_parser("assess-removals")
    cap_assess.add_argument("base"); cap_assess.add_argument("candidate"); cap_assess.add_argument("--repo")
    own = sub.add_parser("ownership").add_subparsers(dest="action", required=True)
    op = own.add_parser("propose")
    op.add_argument("owner_id"); op.add_argument("resource")
    op.add_argument("--owner-principal", required=True); op.add_argument("--rationale", required=True)
    op.add_argument("--session", required=True); op.add_argument("--repo")
    oi = own.add_parser("inspect"); oi.add_argument("owner_id"); oi.add_argument("--repo")
    oa = own.add_parser("activate"); oa.add_argument("owner_id")
    oa.add_argument("--session", required=True); oa.add_argument("--authorization", required=True)
    oa.add_argument("--repo")
    oc = own.add_parser("check"); oc.add_argument("resource")
    oc.add_argument("--session", required=True); oc.add_argument("--repo")
    dbc = sub.add_parser("database-change").add_subparsers(dest="action", required=True)
    dbr = dbc.add_parser("register")
    dbr.add_argument("--session", required=True); dbr.add_argument("--manifest", required=True)
    dbi = dbc.add_parser("inspect"); dbi.add_argument("change_id")
    dbrs = dbc.add_parser("reserve"); dbrs.add_argument("change_id")
    dbrs.add_argument("--session", required=True); dbrs.add_argument("--ttl", type=int, default=300)
    dba = dbc.add_parser("mark-applied"); dba.add_argument("change_id")
    dba.add_argument("--session", required=True); dba.add_argument("--fence", type=int, required=True)
    dba.add_argument("--ledger-key", required=True)
    depa = sub.add_parser("dependency-assessment").add_subparsers(dest="action", required=True)
    dep_rec = depa.add_parser("record")
    dep_rec.add_argument("--session", required=True); dep_rec.add_argument("--manifest", required=True)
    dep_rec.add_argument("--repo")
    dep_ins = depa.add_parser("inspect"); dep_ins.add_argument("assessment_id")
    dep_ins.add_argument("--repo")
    dep_val = depa.add_parser("validate")
    for arg in ("base", "source", "target"):
        dep_val.add_argument(arg)
    dep_val.add_argument("--session", required=True); dep_val.add_argument("--repo")
    ga = sub.add_parser("generated-artifact").add_subparsers(dest="action", required=True)
    gar = ga.add_parser("record")
    gar.add_argument("--session", required=True)
    for arg in ("base", "source", "target"):
        gar.add_argument(arg)
    gar.add_argument("--generator", required=True)
    gar.add_argument("--generator-version", required=True)
    gar.add_argument("--owner", required=True)
    gar.add_argument("--parameters-sha256", required=True)
    gar.add_argument("--source-file", action="append", default=[])
    gar.add_argument("--checkpoint"); gar.add_argument("--repo")
    gav = ga.add_parser("validate")
    for arg in ("base", "source", "target"):
        gav.add_argument(arg)
    gav.add_argument("--session", required=True); gav.add_argument("--repo")
    env = sub.add_parser("environment").add_subparsers(dest="action", required=True)
    ec = env.add_parser("fingerprint"); ec.add_argument("--repo")
    ev = env.add_parser("compare"); ev.add_argument("fingerprint")
    ev.add_argument("--repo")
    ext = sub.add_parser("external-operation").add_subparsers(dest="action", required=True)
    for name in ("prepare", "inspect", "begin", "finish", "unknown", "reconcile"):
        item = ext.add_parser(name); item.add_argument("key")
        if name != "inspect": item.add_argument("--session", required=True)
    ext.choices["prepare"].add_argument("--operation", required=True)
    ext.choices["prepare"].add_argument("--target", required=True)
    ext.choices["prepare"].add_argument("--request", required=True)
    ext.choices["prepare"].add_argument("--authorization", required=True)
    ext.choices["prepare"].add_argument("--task"); ext.choices["prepare"].add_argument("--case")
    for name in ("finish", "reconcile"):
        ext.choices[name].add_argument("--result", required=True)
        ext.choices[name].add_argument("--evidence", action="append", required=True)
    ext.choices["finish"].add_argument("--confirmed", action="store_true")
    ext.choices["unknown"].add_argument("--reason", required=True)
    init = sub.choices["init"]
    init.add_argument("--interactive", action="store_true")
    init.add_argument("--profile", choices=["standalone", "collaborative", "enterprise", "strict", "custom"])
    for flag in ("dry-run", "adopt-existing", "repair", "upgrade"):
        init.add_argument("--" + flag, action="store_true")
    init.add_argument("--project"); init.add_argument("--target-branch")
    init.add_argument("--config")
    sub.choices["watch"].add_argument("--agent")
    sub.choices["watch"].add_argument("--interval", type=float, default=1.0)
    sub.choices["watch"].add_argument("--scope", choices=["project", "session"])
    sub.choices["watch"].add_argument("--session")
    sub.choices["watch"].add_argument("--runtime-id")
    sub.choices["watch"].add_argument("--duration", type=float)
    sub.choices["watch"].add_argument("--once", action="store_true")
    def group(name, commands):
        g = sub.add_parser(name).add_subparsers(dest="action", required=True)
        return {x: g.add_parser(x) for x in commands}
    a = group("agent", "register list heartbeat unregister".split())
    a["register"].add_argument("--provider", required=True); a["register"].add_argument("--session")
    a["register"].add_argument("--agent-id"); a["register"].add_argument("--role", default="developer")
    a["heartbeat"].add_argument("agent_id"); a["heartbeat"].add_argument("--status", default="AVAILABLE")
    a["unregister"].add_argument("agent_id")
    m = group("message", "send broadcast inbox reply ack wait".split())
    for name in ("send", "broadcast", "reply"):
        q = m[name]; q.add_argument("--sender", required=True); q.add_argument("--type", default="ANNOUNCEMENT")
        q.add_argument("--payload", required=True, help="JSON object"); q.add_argument("--priority", type=int, default=5)
        q.add_argument("--idempotency-key")
        for selector in ("session", "user", "agent-type", "role", "team", "project", "agent"):
            q.add_argument("--to-" + selector, action="append")
    m["reply"].add_argument("--reply-to", required=True)
    m["inbox"].add_argument("agent_id"); m["ack"].add_argument("agent_id"); m["ack"].add_argument("message_id")
    m["ack"].add_argument("--processed", action="store_true")
    m["wait"].add_argument("agent_id"); m["wait"].add_argument("--timeout", type=int, default=30)
    t = group("task", "create claim assign delegate update list complete inbox pending accept reject start progress submit-result".split())
    t["create"].add_argument("--creator", required=True); t["create"].add_argument("--title", required=True)
    t["create"].add_argument("--dependency", action="append"); t["create"].add_argument("--acceptance", default="")
    t["create"].add_argument("--distributed", action="store_true")
    t["create"].add_argument("--description", default="")
    t["create"].add_argument("--project", default="")
    t["create"].add_argument("--risk", default="LOW")
    t["create"].add_argument("--required-role")
    t["create"].add_argument("--capability", action="append")
    t["create"].add_argument("--resource", action="append")
    t["create"].add_argument("--case")
    for name in ("claim", "assign", "delegate", "update", "complete"):
        t[name].add_argument("task_id"); t[name].add_argument("--agent", required=True)
    t["assign"].add_argument("--to")
    t["delegate"].add_argument("--to", required=True)
    t["assign"].add_argument("--to-user")
    t["assign"].add_argument("--to-session")
    t["list"].add_argument("--distributed", action="store_true")
    for name in ("inbox", "pending"): t[name].add_argument("session_id")
    for name in ("accept", "reject", "start", "progress", "submit-result"):
        t[name].add_argument("task_id"); t[name].add_argument("--session", required=True)
    for name in ("start", "progress", "submit-result"):
        t[name].add_argument("--epoch", type=int, required=True)
    t["progress"].add_argument("--report", required=True)
    t["submit-result"].add_argument("--result", required=True)
    t["update"].add_argument("--state", required=True); t["update"].add_argument("--progress", type=int)
    t["complete"].add_argument("--evidence", required=True)
    l = group("lock", "acquire renew release list inspect transfer".split())
    for name in ("acquire", "renew", "release"):
        l[name].add_argument("resource"); l[name].add_argument("--agent", required=True)
    l["acquire"].add_argument("--mode", choices=["exclusive", "shared", "READ", "INTENT_WRITE", "SHARED_WRITE", "EXCLUSIVE_WRITE", "INTEGRATION", "MAINTENANCE"], default="exclusive")
    l["acquire"].add_argument("--ttl", type=int, default=60)
    l["renew"].add_argument("--fence", type=int, required=True); l["renew"].add_argument("--ttl", type=int, default=60)
    l["release"].add_argument("--fence", type=int, required=True)
    l["inspect"].add_argument("resource")
    l["transfer"].add_argument("resource"); l["transfer"].add_argument("--agent", required=True)
    l["transfer"].add_argument("--to", required=True); l["transfer"].add_argument("--fence", type=int, required=True)
    c = group("context", "publish search sync".split())
    c["publish"].add_argument("--agent", required=True); c["publish"].add_argument("--kind", required=True)
    c["publish"].add_argument("--title", required=True); c["publish"].add_argument("--content", required=True)
    c["search"].add_argument("query")
    g = group("git", "status worktree conflicts preflight sync diff fetch branch integrity incident simulate-merge validate safe-commit safe-push hook-check install-hooks".split())
    from . import git_cli
    git_cli.register(g)
    g["worktree"].add_argument("path"); g["worktree"].add_argument("branch"); g["worktree"].add_argument("--base", default="HEAD")
    g["preflight"].add_argument("queue_id"); g["validate"].add_argument("queue_id")
    g["simulate-merge"].add_argument("target_oid"); g["simulate-merge"].add_argument("source_oid")
    g["hook-check"].add_argument("--phase", choices=["pre-commit", "pre-push"], required=True)
    g["safe-commit"].add_argument("--session", required=True); g["safe-commit"].add_argument("--message", required=True)
    g["safe-push"].add_argument("--session", required=True); g["safe-push"].add_argument("--remote", required=True)
    r = group("review", "request submit verify".split())
    r["request"].add_argument("--author", required=True); r["request"].add_argument("--subject", required=True)
    r["request"].add_argument("--hash", required=True); r["request"].add_argument("--reviewer")
    r["submit"].add_argument("review_id"); r["submit"].add_argument("--reviewer", required=True)
    r["submit"].add_argument("--verdict", required=True); r["submit"].add_argument("--hash", required=True)
    r["verify"].add_argument("review_id"); r["verify"].add_argument("--hash", required=True)
    f = group("conflict", "detect list inspect propose negotiate resolve escalate".split())
    f["resolve"].add_argument("conflict_id"); f["resolve"].add_argument("--agent", required=True)
    f["resolve"].add_argument("--proposal", required=True)
    f["detect"].add_argument("changeset_id"); f["inspect"].add_argument("conflict_id")
    f["propose"].add_argument("conflict_id"); f["propose"].add_argument("--agent", required=True)
    f["propose"].add_argument("--strategy", required=True); f["propose"].add_argument("--details", required=True)
    f["negotiate"].add_argument("conflict_id"); f["negotiate"].add_argument("--agent", required=True)
    f["negotiate"].add_argument("--accept", type=int, required=True)
    f["escalate"].add_argument("conflict_id")
    ss = group("session", "start end context create list current inspect status suspend resume terminate checkpoint heartbeat".split())
    ss["start"].add_argument("--agent-type", required=True)
    ss["start"].add_argument("--project", default="")
    ss["start"].add_argument("--team", default="")
    ss["start"].add_argument("--role", default="developer")
    ss["start"].add_argument("--resume")
    ss["start"].add_argument("--case")
    ss["end"].add_argument("session_id")
    ss["context"].add_argument("session_id")
    ss["context"].add_argument("--resume", action="store_true")
    ss["create"].add_argument("--agent-type", required=True); ss["create"].add_argument("--project", default="")
    ss["create"].add_argument("--team", default=""); ss["create"].add_argument("--role", default="developer")
    ss["create"].add_argument("--parent"); ss["create"].add_argument("--native-id")
    for flag in ("me", "user", "agent-type", "project", "status"):
        ss["list"].add_argument("--" + flag, action="store_true" if flag == "me" else "store")
    for name in ("inspect", "status", "suspend", "resume", "terminate", "checkpoint", "heartbeat"):
        ss[name].add_argument("session_id")
    ss["status"].add_argument("state"); ss["checkpoint"].add_argument("--data", required=True)
    i = group("identity", "validate inspect".split()); i["inspect"].add_argument("--session")
    u = group("user", "list inspect agents sessions".split())
    for name in ("inspect", "agents", "sessions"): u[name].add_argument("user_id")
    au = group("audit", ["verify"])
    from . import accc_cli
    accc_cli.register(group)
    from . import qa_cli
    qa_cli.register(group)
    from . import emergency_cli
    emergency_cli.register(group)
    from . import communication_cli
    communication_cli.register(group)
    from . import instruction_cli
    instruction_cli.register(group)
    from . import case_cli
    case_cli.register(group)
    sup = group("supervision", "assigned-tasks task-status request-correction".split())
    for name in sup: sup[name].add_argument("--session", required=True)
    for name in ("task-status", "request-correction"): sup[name].add_argument("task_id")
    sup["request-correction"].add_argument("--reason", required=True)
    return p

def _recipients(s: Storage, args) -> tuple[list[str], dict]:
    selectors = {x: getattr(args, "to_" + x.replace("-", "_"), None) or [] for x in
                 ("session", "user", "agent-type", "role", "team", "project", "agent")}
    if not any(selectors.values()): raise ACPError("recipient selector required")
    agents = Registry(s).list()
    sessions = {x["session_id"]: x for x in s.list("sessions")}
    for user in selectors["user"]:
        matched = {x.get("principal") for x in sessions.values()
                   if user in (x.get("developer_id"), x.get("os_identity", {}).get("name"))}
        if len(matched) > 1:
            raise ACPError("ambiguous user; use OS principal or SID", 3)
    selected = set(selectors["agent"])
    for a in agents:
        session = sessions.get(a["session_id"], {})
        if any((
            session.get("session_id") in selectors["session"],
            session.get("developer_id") in selectors["user"] or session.get("os_identity", {}).get("name") in selectors["user"],
            session.get("agent_type") in selectors["agent-type"],
            a.get("role") in selectors["role"],
            session.get("team") in selectors["team"],
            session.get("project") in selectors["project"],
        )): selected.add(a["agent_id"])
    return sorted(selected), selectors

def dashboard(s: Storage) -> dict:
    from acp.qa.traceability import Traceability
    from acp.presence.service import Presence
    agents = Registry(s).list(); sessions = s.list("sessions"); tasks = s.list("tasks")
    public_sessions = [visible_session(x) for x in sessions]
    decisions = s.list("decisions/requests")
    approvals = s.list("approvals/requests")
    artifacts = s.list("artifacts/registry")
    try: guardrail_coverage = s.read("guardrails/coverage/latest.json")
    except ACPError as exc:
        if exc.code != 3: raise
        guardrail_coverage = None
    return {"agents": agents, "developers": sorted({a["developer_id"] for a in agents}),
            "sessions": public_sessions, "tasks_active": [t for t in tasks if t["state"] == "IN_PROGRESS"],
            "tasks_pending": [t for t in tasks if t["state"] == "PENDING"],
            "dependencies": {t["task_id"]: t["dependencies"] for t in tasks if t["dependencies"]},
            "messages_pending": sum(len(Messenger(s).inbox(a["agent_id"])) for a in agents
                                    if a["status"] not in ("OFFLINE", "STALE") and a["os_identity"] == identity()),
            "locks": s.list("locks"), "conflicts": s.list("conflicts"), "reviews": s.list("reviews"),
            "git": GitCoordinator(s).status(), "stale_sessions": [x for x in sessions if time.time() - x.get("heartbeat_epoch", 0) > 90],
            "events": s.list("events")[-50:], "security_alerts": [],
            "workspaces": s.list("workspaces"), "changesets": s.list("changesets"),
            "merge_queue": s.list("merge-queues"),
            "decisions_pending": [{"decision_id": d["decision_id"], "category": d["category"],
                                   "risk": d["risk"], "state": d["state"]} for d in decisions if d["state"] == "PENDING"],
            "approvals_pending": [{"request_id": a["request_id"], "artifact_id": a["artifact_id"],
                                   "state": a["state"], "quorum": a.get("quorum")} for a in approvals
                                  if a["state"] in ("PENDING_APPROVAL", "PARTIALLY_APPROVED")],
            "artifacts_by_risk": {risk: sum(x["risk"]["level"] == risk for x in artifacts)
                                  for risk in ("LOW", "MEDIUM", "HIGH", "CRITICAL")},
            "execution_authorizations": len(s.list("execution/authorizations")),
            "roles_effective": {x["session_id"]: x.get("role") for x in sessions},
            "qa_test_runs": s.list("qa/test-runs")[-20:],
            "defects": s.list("defects"),
            "traceability_gaps": Traceability(s).gaps(),
            "handoffs": s.list("handoffs"),
            "qa_certifications": s.list("qa/certifications"),
            "ai_resources": s.list("ai/registry"),
            "presence": Presence(s).list(),
            "session_failures": s.list("incidents/session-failures"),
            "notifications_pending": len(Presence(s).notifications()),
            "guardrail_coverage": guardrail_coverage,
            "guardrail_drift_incidents": len(s.list("guardrails/drift")),
            "distributed_tasks_pending": len([x for x in s.list("tasks/registry")
                                               if x.get("state") == "PENDING_ACCEPTANCE"]),
            "instructions_issued": len([x for x in s.list("instructions/status")
                                         if x.get("status") == "ISSUED"]),
            "development_cases": [{"case_id": x["case_id"], "state": x["state"]}
                                  for x in s.list("development-cases/registry")
                                  if identity() in x.get("members", {})]}

def visible_session(record: dict) -> dict:
    if record.get("principal") == identity(): return record
    return {k: v for k, v in record.items() if k not in ("checkpoint", "native_session_id", "runtime")}

def execute(args, s: Storage):
    cmd, action = args.command, getattr(args, "action", None)
    if cmd == "policy-epoch":
        from acp.consistency.policy_epoch import PolicyEpoch
        epochs = PolicyEpoch(s, Path(args.repo or Path.cwd()))
        return epochs.current() if action == "current" else epochs.validate(args.epoch, args.sha256)
    if cmd == "control-plane":
        from acp.consistency.health import inspect
        return inspect(s)
    if cmd == "dependency-graph":
        from acp.consistency.dependency_graph import GlobalDependencyGraph
        graph = GlobalDependencyGraph(s, Path(args.repo or Path.cwd()))
        if action == "build":
            declarations = json.loads(Path(args.declarations).read_text()) if args.declarations else []
            return graph.build(declarations)
        return graph.impact(args.graph_id, args.resource, transitive=not args.direct_only)
    if cmd == "capability":
        from acp.consistency.capabilities import FunctionalCapabilities
        registry = FunctionalCapabilities(s, Path(args.repo or Path.cwd()))
        if action == "register":
            return registry.register(args.session, json.loads(Path(args.manifest).read_text()))
        if action == "list": return registry.list()
        if action == "inspect": return registry.inspect(args.capability_id)
        return registry.protected_removals(args.base, args.candidate)
    if cmd == "semantic-alignment":
        from acp.consistency.semantic_alignment import SemanticAlignment
        manager = SemanticAlignment(s)
        if action == "submit":
            return manager.submit(args.session, args.scope_id, args.requirements_sha256,
                                  json.loads(Path(args.manifest).read_text()), case_id=args.case)
        if action == "reconcile":
            return manager.reconcile(args.session, args.scope_id, case_id=args.case)
        return manager.compare(args.session, args.scope_id, case_id=args.case)
    if cmd == "ownership":
        from acp.consistency.ownership import Ownership
        registry = Ownership(s, Path(args.repo or Path.cwd()))
        if action == "propose":
            return registry.propose(args.session, args.owner_id, args.resource,
                                    args.owner_principal, args.rationale)
        if action == "inspect": return registry.inspect(args.owner_id)
        if action == "activate": return registry.activate(args.owner_id, args.session, args.authorization)
        return registry.check(args.session, args.resource)
    if cmd == "database-change":
        from acp.consistency.database import DatabaseChanges
        database = DatabaseChanges(s)
        if action == "register":
            document = json.loads(Path(args.manifest).read_text())
            required = {"apiVersion", "kind", "change_id", "engine", "environment", "instance", "schema", "object_type",
                        "name", "proposed_change", "initial_state", "sequence", "preconditions",
                        "postconditions", "dependencies", "compatibility", "tests", "recovery"}
            if (not isinstance(document, dict) or required - document.keys()
                    or set(document) - required - {"case_id", "task_id"}):
                raise ACPError("invalid database change manifest")
            if document["apiVersion"] != "acp.cirp/v1" or document["kind"] != "DatabaseChange":
                raise ACPError("unsupported database change contract")
            return database.register(args.session, document["change_id"],
                                     **{k: v for k, v in document.items()
                                        if k not in ("apiVersion", "kind", "change_id")})
        if action == "inspect": return database.inspect(args.change_id)
        if action == "reserve": return database.reserve(args.change_id, args.session, ttl=args.ttl)
        return database.mark_applied(args.change_id, args.session,
                                     fence=args.fence, ledger_key=args.ledger_key)
    if cmd == "dependency-assessment":
        from acp.consistency.dependencies import DependencyAssessments
        assessment = DependencyAssessments(s, Path(args.repo or Path.cwd()))
        if action == "inspect": return assessment.inspect(args.assessment_id)
        if action == "validate":
            return assessment.validate_candidate(args.base, args.source, args.target, args.session)
        document = json.loads(Path(args.manifest).read_text())
        required = {"apiVersion", "kind", "assessment_id", "base", "source", "target",
                    "impact", "compatibility", "direct", "transitive", "licenses", "security",
                    "consumers", "environments", "tests", "evidence"}
        if not isinstance(document, dict) or set(document) != required or \
                document["apiVersion"] != "acp.cirp/v1" or document["kind"] != "DependencyAssessment":
            raise ACPError("invalid dependency assessment contract")
        return assessment.record(args.session, document["assessment_id"],
                                 document["base"], document["source"], document["target"],
                                 **{k: v for k, v in document.items() if k not in
                                    {"apiVersion", "kind", "assessment_id", "base", "source", "target"}})
    if cmd == "generated-artifact":
        from acp.consistency.generated_artifacts import GeneratedArtifacts
        artifacts = GeneratedArtifacts(s, Path(args.repo or Path.cwd()))
        if action == "validate":
            return artifacts.validate_candidate(args.base, args.source, args.target, args.session)
        return artifacts.record(args.session, args.base, args.source, args.target,
                                generator=args.generator, generator_version=args.generator_version,
                                owner=args.owner, parameters_sha256=args.parameters_sha256,
                                sources=args.source_file, checkpoint_id=args.checkpoint)
    if cmd == "environment":
        from acp.consistency.environment import capture, compare
        repo = Path(args.repo or Path.cwd())
        if action == "fingerprint": return capture(repo)
        return compare(json.loads(Path(args.fingerprint).read_text()), repo)
    if cmd == "plan-ledger":
        from acp.consistency.plan_ledger import PlanLedger
        ledger = PlanLedger(s)
        if action == "inspect": return ledger.inspect(args.case_id)
        if action == "status": return ledger.status(args.case_id, args.session)
        if action == "implemented": return ledger.mark_implemented(args.case_id, args.step_id, args.session)
        if action == "verify": return ledger.verify(args.case_id, args.step_id, args.session)
        manifest = json.loads(Path(args.manifest).read_text())
        if not isinstance(manifest, dict) or set(manifest) != {"apiVersion", "kind", "steps"} or \
                manifest["apiVersion"] != "acp.cirp/v1" or manifest["kind"] != "ImplementationPlan":
            raise ACPError("invalid implementation plan contract")
        return ledger.register(args.case_id, args.session, manifest["steps"])
    if cmd == "architecture":
        from acp.consistency.architecture import evaluate_candidate
        return evaluate_candidate(Path(args.repo or Path.cwd()), args.base, args.source, args.target)
    if cmd == "namespace":
        from acp.consistency.namespaces import Namespaces
        n = Namespaces(s)
        if action == "inspect": return n.inspect(args.namespace, args.identifier)
        if action == "reserve":
            return n.reserve(args.namespace, args.identifier, args.session,
                             task_id=args.task, case_id=args.case, ttl=args.ttl)
        if action == "use": return n.mark_used(args.namespace, args.identifier, args.session, args.fence, args.reference)
        if action == "release": return n.release(args.namespace, args.identifier, args.session, args.fence)
    if cmd == "external-operation":
        from acp.consistency.external_operations import ExternalOperations
        ledger = ExternalOperations(s)
        if action == "inspect": return ledger.inspect(args.key)
        if action == "prepare":
            return ledger.prepare(args.session, operation=args.operation, target=args.target,
                                  request=json.loads(args.request), idempotency_key=args.key,
                                  authorization_id=args.authorization, task_id=args.task, case_id=args.case)
        if action == "begin": return ledger.begin(args.key, args.session)
        if action == "finish":
            return ledger.finish(args.key, args.session, result=json.loads(args.result),
                                 confirmed=args.confirmed, evidence=args.evidence)
        if action == "unknown": return ledger.unknown(args.key, args.session, reason=args.reason)
        if action == "reconcile":
            return ledger.reconcile(args.key, args.session, result=json.loads(args.result), evidence=args.evidence)
    if cmd == "init":
        from .bootstrap import initialize, read_config
        if args.interactive: raise ACPError("interactive init requires a terminal wizard not yet available; use explicit flags", 5)
        config = read_config(args.config) if args.config else {}
        return initialize(s, profile=args.profile or config.get("profile", "standalone"), dry_run=args.dry_run,
                          adopt_existing=args.adopt_existing, repair=args.repair,
                          upgrade=args.upgrade, project=args.project or config.get("project"),
                          target_branch=args.target_branch or config.get("target_branch"))
    if cmd == "doctor": return s.doctor()
    if cmd == "preflight":
        from acp.consistency.preflight import run
        fences = {}
        for item in args.fence or []:
            resource, separator, token = item.rpartition("=")
            if not separator or not resource: raise ACPError("invalid fence argument")
            fences[resource] = int(token)
        return run(s, args.session, args.operation, workspace_id=args.workspace,
                   task_id=args.task, changeset_id=args.changeset,
                   queue_id=args.queue, fences=fences)
    if cmd == "whoami": return os_resolve()
    if cmd in ("dashboard", "status"): return dashboard(s)
    if cmd == "watch":
        if args.scope:
            from .watcher.service import Supervisor
            return Supervisor(s, scope=args.scope, session_id=args.session,
                              runtime_id=args.runtime_id).run(interval=args.interval,
                                                               duration=args.duration, once=args.once)
        return watch(s, agent_id=args.agent, interval=args.interval, duration=args.duration)
    if cmd == "agent":
        reg = Registry(s)
        if action == "register": return reg.register(identity(), args.provider, agent_id=args.agent_id, session_id=args.session, role=args.role)
        if action == "list": return reg.list()
        if action == "heartbeat": return reg.heartbeat(args.agent_id, args.status)
        if action == "unregister": return reg.unregister(args.agent_id)
    if cmd == "message":
        m = Messenger(s)
        if action in ("send", "broadcast", "reply"):
            payload = json.loads(args.payload)
            recipients, selectors = _recipients(s, args) if action != "broadcast" else ([], {"broadcast": True})
            prior = None
            if action == "reply":
                prior = next((x for folder in ("messages/inbox", "messages/broadcast") for x in s.list(folder)
                              if x["message_id"] == args.reply_to), None)
                if prior is None: raise ACPError("original message missing", 3)
            result = m.send(args.sender, recipients, args.type, payload, priority=args.priority,
                            idempotency_key=args.idempotency_key, broadcast=action == "broadcast",
                            correlation_id=prior["correlation_id"] if prior else None,
                            causation_id=prior["message_id"] if prior else None,
                            thread_id=prior["thread_id"] if prior else None,
                            original_recipients=selectors)
            return result
        if action == "inbox": return m.inbox(args.agent_id)
        if action == "ack": return m.ack(args.agent_id, args.message_id, args.processed)
        if action == "wait":
            end = time.monotonic() + args.timeout
            while time.monotonic() < end:
                found = m.inbox(args.agent_id)
                if found: return found
                time.sleep(.25)
            return []
    if cmd == "task":
        t = Tasks(s)
        from .tasks.assignment import TaskAssignments
        distributed = TaskAssignments(s)
        if action == "create" and args.distributed:
            return distributed.create(args.creator, args.title, description=args.description,
                                      project=args.project, acceptance=args.acceptance,
                                      dependencies=args.dependency, required_role=args.required_role,
                                      capabilities=args.capability, resources=args.resource, risk=args.risk,
                                      case_id=args.case)
        if action == "create": return t.create(args.creator, args.title, dependencies=args.dependency, acceptance=args.acceptance)
        if action == "list": return s.list("tasks/registry") if args.distributed else s.list("tasks")
        if action in ("inbox", "pending"): return distributed.inbox(args.session_id)
        if action == "accept": return distributed.accept(args.task_id, args.session)
        if action == "reject": return distributed.accept(args.task_id, args.session, reject=True)
        if action == "start": return distributed.start(args.task_id, args.session, args.epoch)
        if action == "progress": return distributed.progress(args.task_id, args.session, args.epoch, json.loads(args.report))
        if action == "submit-result":
            return distributed.submit_result(args.task_id, args.session, args.epoch, json.loads(args.result))
        if action == "claim": return t.claim(args.task_id, args.agent)
        if action == "assign" and (args.to_user or args.to_session):
            return distributed.assign(args.task_id, args.agent,
                                      mode="USER_ASSIGNMENT" if args.to_user else "DIRECT_SESSION",
                                      recipient=args.to_user or args.to_session)
        if action in ("assign", "delegate"):
            if not args.to: raise ACPError("--to required for legacy task assignment")
            return t.assign(args.task_id, args.agent, args.to)
        if action == "update": return t.update(args.task_id, args.agent, args.state, progress=args.progress)
        if action == "complete": return t.update(args.task_id, args.agent, "COMPLETED", evidence=[args.evidence])
    if cmd == "lock":
        l = Locks(s)
        if action == "acquire": return l.acquire(args.resource, args.agent, mode=args.mode, ttl=args.ttl)
        if action == "renew": return l.renew(args.resource, args.agent, args.fence, args.ttl)
        if action == "release": return l.release(args.resource, args.agent, args.fence)
        if action == "list": return s.list("locks")
        if action == "inspect":
            from .locking.lease_manager import LeaseManager
            return LeaseManager(s).status(args.resource)
        if action == "transfer": raise ACPError("lock transfer requires accepted negotiation", 5)
    if cmd == "context":
        c = Context(s)
        if action == "publish": return c.publish(args.agent, args.kind, args.title, args.content)
        if action == "search": return c.search(args.query)
        if action == "sync": return s.list("context")
    if cmd == "git":
        if action in ("branch", "integrity", "incident", "diff", "fetch", "sync"):
            from . import git_cli
            return git_cli.execute(args, s)
        g = GitCoordinator(s)
        if action == "status": return g.status()
        if action == "conflicts": return g.conflicts()
        if action == "worktree": return g.worktree(args.path, args.branch, args.base)
        if action in ("preflight", "validate"):
            from .integration.merge_queue import MergeQueue
            return MergeQueue(s).validate(args.queue_id)
        if action == "simulate-merge":
            from .git.merge_simulator import simulate
            return simulate(__import__("pathlib").Path.cwd(), args.target_oid, args.source_oid)
        if action == "hook-check":
            from .git.hook_guard import check
            sid = os.getenv("ACP_SESSION_ID")
            if not sid: raise ACPError("ACP_SESSION_ID required by Git hook", 5)
            return check(s, sid, args.phase)
        if action == "install-hooks":
            from .git.branch_manager import git
            root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
            existing = git(root, "config", "--get", "core.hooksPath", check=False)
            destination = str(root / ".githooks")
            if existing and existing != destination:
                raise ACPError("existing core.hooksPath must be reconciled manually", 5)
            git(root, "config", "core.hooksPath", destination)
            return {"hooks_path": destination, "cooperative": True}
        if action == "safe-commit":
            from .git.hook_guard import check
            from .git.branch_manager import git
            report = check(s, args.session, "pre-commit")
            if not report["staged"]: raise ACPError("nothing staged", 3)
            p = subprocess.run(["git", "commit", "-m", args.message], cwd=Path.cwd(),
                               env={**os.environ, "ACP_SESSION_ID": args.session}, capture_output=True, text=True)
            if p.returncode: raise ACPError(p.stderr.strip() or p.stdout.strip() or "commit failed", 3)
            return {"commit": git(Path.cwd(), "rev-parse", "HEAD"), "checked_files": report["staged"]}
        if action == "safe-push":
            from .git.hook_guard import check
            from .git.branch_manager import git
            report = check(s, args.session, "pre-push")
            p = subprocess.run(["git", "push", args.remote, "HEAD:refs/heads/" + report["branch"]],
                               cwd=Path.cwd(), env={**os.environ, "ACP_SESSION_ID": args.session},
                               capture_output=True, text=True)
            if p.returncode: raise ACPError(p.stderr.strip() or "push failed", 3)
            return {"remote": args.remote, "branch": report["branch"], "result": p.stdout.strip()}
    if cmd == "review":
        r = Reviews(s)
        if action == "request": return r.request(args.author, args.subject, args.hash, args.reviewer)
        if action == "submit": return r.submit(args.review_id, args.reviewer, args.verdict, args.hash)
        if action == "verify": return r.verify(args.review_id, args.hash)
    if cmd == "conflict":
        if action == "list": return s.list("conflicts")
        if action == "resolve": return Conflicts(s).resolve(args.conflict_id, args.agent, args.proposal)
        if action == "inspect": return s.read(f"conflicts/{args.conflict_id}.json")
        if action == "detect":
            from .conflicts.detector import detect_impact
            return detect_impact(s, s.read(f"changesets/{args.changeset_id}.json"))
        if action == "propose":
            from .conflicts.negotiator import Negotiator
            return Negotiator(s).propose(args.conflict_id, args.agent, args.strategy, args.details)
        if action == "negotiate":
            from .conflicts.negotiator import Negotiator
            return Negotiator(s).accept(args.conflict_id, args.agent, args.accept)
        if action == "escalate": raise ACPError("human escalation requires configured governance route", 5)
    if cmd == "session":
        if action == "start":
            from .sessions.bootstrap import start
            return start(s, args.agent_type, project=args.project, team=args.team,
                         role=args.role, resume_id=args.resume, case_id=args.case)
        if action == "end":
            from .sessions.bootstrap import end
            return end(s, args.session_id)
        if action == "context":
            from .sessions.context import snapshot
            return snapshot(s, args.session_id)
        if action == "create":
            record = lifecycle.create(s, args.agent_type, project=args.project, team=args.team, role=args.role,
                                      parent_id=args.parent, native_id=args.native_id)
            parent_agent = s.read(f"sessions/{safe_id(args.parent)}.json")["agent_id"] if args.parent else None
            Registry(s).register(identity(), args.agent_type, agent_id=record["agent_id"], session_id=record["session_id"],
                                 parent_id=parent_agent, role=args.role)
            return record
        if action == "list":
            records = s.list("sessions")
            if args.me: records = [x for x in records if x.get("principal") == identity()]
            for field, value in (("developer_id", args.user), ("agent_type", args.agent_type),
                                 ("project", args.project), ("status", args.status)):
                if value:
                    records = [x for x in records if x.get(field) == value or
                               (field == "developer_id" and x.get("os_identity", {}).get("name") == value)]
            return [visible_session(x) for x in records]
        if action == "current":
            sid = os.getenv("ACP_SESSION_ID")
            if not sid: raise ACPError("ACP_SESSION_ID not set", 3)
            record = session_resolve(s, sid)
            if record.get("principal") != identity(): raise ACPError("session belongs to another OS identity", 5)
            return record
        if action == "inspect":
            record = session_resolve(s, args.session_id)
            if record.get("principal") != identity(): raise ACPError("session belongs to another OS identity", 5)
            return record
        if action == "resume":
            result = recovery.resume(s, args.session_id)
            Registry(s).heartbeat(result["agent_id"], "AVAILABLE")
            from acp.presence.service import Presence
            Presence(s).online(args.session_id)
            return result
        if action == "checkpoint": return checkpoint.save(s, args.session_id, json.loads(args.data))
        target = {"suspend": "SUSPENDED", "terminate": "TERMINATED", "heartbeat": "AVAILABLE"}.get(action, getattr(args, "state", None))
        result = lifecycle.status(s, args.session_id, target)
        if action == "terminate":
            Registry(s).unregister(result["agent_id"])
            from acp.presence.service import Presence
            Presence(s).offline(args.session_id)
        elif action == "suspend": Registry(s).heartbeat(result["agent_id"], "WAITING")
        elif action == "heartbeat":
            Registry(s).heartbeat(result["agent_id"])
            from acp.presence.service import Presence
            try: s.read(f"presence/sessions/{safe_id(args.session_id)}.json")
            except ACPError as exc:
                if exc.code != 3: raise
            else: Presence(s).heartbeat(args.session_id, result["runtime"]["instance_id"])
        return result
    if cmd == "identity":
        if action == "inspect": return visible_session(session_resolve(s, args.session)) if args.session else os_resolve()
        if action == "validate": return {"valid": True, "identity": os_resolve()}
    if cmd == "user":
        records = s.list("sessions")
        if action == "list": return sorted({x["developer_id"] for x in records})
        records = [x for x in records if x["developer_id"] == args.user_id or
                   x.get("os_identity", {}).get("name") == args.user_id]
        if action == "inspect": return {"user": args.user_id, "sessions": len(records)}
        if action == "sessions": return [visible_session(x) for x in records]
        if action == "agents": return [a for a in Registry(s).list() if a["developer_id"] == args.user_id]
    if cmd == "audit" and action == "verify":
        from .storage import digest
        records = s.list("audit")
        bad = [x.get("event_id") for x in records if x.get("hash") != digest({k: v for k, v in x.items() if k != "hash"})]
        return {"valid": not bad, "records": len(records), "altered": bad}
    if cmd in ("workspace", "changeset", "resource", "concurrency", "merge", "checkpoint", "quality-gate",
               "artifact", "approval", "execution", "governance", "decision"):
        from . import accc_cli
        return accc_cli.execute(args, s)
    if cmd in ("role", "qa", "defect", "quality", "trace", "handoff", "certification", "ai-resource", "ai-pin", "guardrail"):
        from . import qa_cli
        return qa_cli.execute(args, s)
    if cmd in ("change", "incident", "break-glass"):
        from . import emergency_cli
        return emergency_cli.execute(args, s) if cmd == "change" else emergency_cli.execute_other(args, s)
    if cmd in ("communication", "presence", "availability", "heartbeat", "notification", "human-availability", "event"):
        from . import communication_cli
        return communication_cli.execute(args, s)
    if cmd == "instruction":
        from . import instruction_cli
        return instruction_cli.execute(args, s)
    if cmd == "case":
        from . import case_cli
        return case_cli.execute(args, s)
    if cmd == "supervision":
        from .supervision.task_monitor import TaskMonitor
        monitor = TaskMonitor(s)
        if action == "assigned-tasks": return monitor.assigned(args.session)
        if action == "task-status": return monitor.status(args.task_id, args.session)
        if action == "request-correction":
            return monitor.request_correction(args.task_id, args.session, args.reason)
    raise ACPError("unimplemented command", 2)

def watch(s: Storage, agent_id: str | None = None, interval: float = 1.0, duration: float | None = None):
    if interval < .2: raise ACPError("watch interval must be at least 0.2 seconds")
    session_id = None
    if agent_id:
        from acp.core import own_agent
        session_id = own_agent(s, agent_id)["session_id"]
    started = time.monotonic(); seen = set(); last_git_check = 0.0
    while duration is None or time.monotonic() - started < duration:
        Messenger(s).sweep_expired()
        if time.monotonic() - last_git_check > 10:
            from acp.presence.service import Presence
            Presence(s).reconcile()
            from acp.messaging.service import ReliableMessages
            ReliableMessages(s).reconcile()
            from acp.git.guardian import monitor
            sessions = {x["session_id"]: x for x in s.list("sessions")}
            for workspace in s.list("workspaces"):
                if (workspace.get("state") == "ACTIVE"
                        and sessions.get(workspace["session_id"], {}).get("principal") == identity()):
                    try: monitor(s, workspace["workspace_id"])
                    except ACPError as exc:
                        print(json.dumps({"git_monitor_error": str(exc), "workspace_id": workspace["workspace_id"]}), flush=True)
            last_git_check = time.monotonic()
        for item in s.list("events"):
            if not session_id or not (item.get("session_id") == session_id
                                      or item.get("agent_id") == agent_id):
                continue
            if item["event_id"] not in seen:
                seen.add(item["event_id"])
                print(json.dumps({"event": item}), flush=True)
        time.sleep(interval)
    return {"observed": len(seen)}

def _interactive_init(args, config: dict, *, input_stream=None, prompt_stream=None) -> Path | None:
    input_stream = input_stream or sys.stdin
    prompt_stream = prompt_stream or sys.stderr
    if not input_stream.isatty(): raise ACPError("interactive init requires a terminal", 5)
    from .bootstrap import discover
    inventory = discover()
    def ask(label: str, default: str) -> str:
        prompt_stream.write(f"{label} [{default}]: ")
        prompt_stream.flush()
        answer = input_stream.readline()
        if not answer: raise ACPError("interactive init cancelled", 5)
        return answer.strip() or default
    args.profile = ask("Perfil", args.profile or config.get("profile", "standalone"))
    args.project = ask("Proyecto", args.project or config.get("project", Path(inventory["repo"]).name))
    args.target_branch = ask("Rama destino", args.target_branch or config.get("target_branch", inventory["branch"] or "develop"))
    root = None
    if not os.getenv("ACP_HOME"):
        default_home = config.get("acp_home", str(root_path()))
        root = Path(ask("ACP_HOME absoluto", default_home))
        if not root.is_absolute(): raise ACPError("ACP_HOME must be absolute", 2)
    args.interactive = False
    return root

def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        root = None
        if args.command == "init":
            from .bootstrap import read_config
            config = read_config(args.config) if args.config else {}
            if args.interactive:
                root = _interactive_init(args, config)
            elif args.config and not os.getenv("ACP_HOME"):
                configured = config.get("acp_home")
                root = Path(configured) if configured else None
        result = execute(args, Storage(root))
        if args.command != "watch" or args.scope or args.duration is not None:
            print(json.dumps({"ok": True, "data": result}, ensure_ascii=False))
        return 0
    except (ACPError, ValueError, json.JSONDecodeError) as exc:
        code = exc.code if isinstance(exc, ACPError) else 2
        print(json.dumps({"ok": False, "error": str(exc), "code": code}), file=sys.stderr)
        return code

def watch_main():
    args = sys.argv[1:]
    return main(["watch", *(args if "--scope" in args else ["--scope", "project", *args])])

if __name__ == "__main__": raise SystemExit(main())
