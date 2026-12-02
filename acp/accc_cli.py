"""ACCC and governance CLI extension; JSON is handled by acp.cli."""
import json
from pathlib import Path

from acp.storage import ACPError, Storage

def register(group):
    w = group("workspace", "create list current validate release".split())
    w["create"].add_argument("--session", required=True); w["create"].add_argument("--task", required=True)
    w["create"].add_argument("--repo"); w["create"].add_argument("--base", default="HEAD"); w["create"].add_argument("--root")
    w["create"].add_argument("--isolation", choices=["auto", "worktree", "clone"], default="auto")
    w["create"].add_argument("--branch-kind", choices=["feature", "hotfix"], default="feature")
    w["validate"].add_argument("workspace_id"); w["validate"].add_argument("--session", required=True)
    w["release"].add_argument("workspace_id"); w["release"].add_argument("--session", required=True)
    c = group("changeset", "propose analyze expand validate list".split())
    c["propose"].add_argument("--session", required=True); c["propose"].add_argument("--task", required=True)
    c["propose"].add_argument("--workspace", required=True); c["propose"].add_argument("--objective", required=True)
    c["propose"].add_argument("--impact", required=True); c["propose"].add_argument("--breaking", action="store_true")
    c["analyze"].add_argument("changeset_id"); c["validate"].add_argument("changeset_id")
    c["expand"].add_argument("changeset_id"); c["expand"].add_argument("--session", required=True)
    c["expand"].add_argument("--impact", required=True)
    res = group("resource", "status dependencies validate".split())
    for name in res: res[name].add_argument("resource")
    con = group("concurrency", "check validate status write".split())
    con["check"].add_argument("changeset_id")
    con["validate"].add_argument("resource"); con["validate"].add_argument("--session", required=True)
    con["validate"].add_argument("--fence", type=int, required=True)
    con["write"].add_argument("--workspace", required=True); con["write"].add_argument("--changeset", required=True)
    con["write"].add_argument("--file", required=True); con["write"].add_argument("--expected-sha")
    con["write"].add_argument("--content-file", required=True); con["write"].add_argument("--agent", required=True)
    con["write"].add_argument("--fence", type=int, required=True)
    merge = group("merge", "enqueue dequeue status validate execute submit-pr".split())
    merge["enqueue"].add_argument("--changeset", required=True); merge["enqueue"].add_argument("--agent", required=True)
    merge["enqueue"].add_argument("--target", required=True); merge["enqueue"].add_argument("--review")
    merge["enqueue"].add_argument("--test-report", action="append")
    merge["enqueue"].add_argument("--fence", action="append", help="RESOURCE=TOKEN")
    merge["enqueue"].add_argument("--authorization")
    merge["enqueue"].add_argument("--change")
    merge["status"].add_argument("--target")
    for name in ("dequeue", "validate", "execute"): merge[name].add_argument("queue_id")
    merge["execute"].add_argument("--agent", required=True)
    merge["submit-pr"].add_argument("queue_id")
    merge["submit-pr"].add_argument("--agent", required=True)
    merge["submit-pr"].add_argument("--organization", required=True)
    merge["submit-pr"].add_argument("--project", required=True)
    merge["submit-pr"].add_argument("--repository", required=True)
    check = group("checkpoint", "create list inspect restore verify".split())
    check["create"].add_argument("--workspace", required=True); check["create"].add_argument("--session", required=True)
    check["create"].add_argument("--reason", required=True)
    for name in ("inspect", "restore", "verify"): check[name].add_argument("checkpoint_id")
    check["restore"].add_argument("--session", required=True); check["restore"].add_argument("--apply", action="store_true")
    q = group("quality-gate", "execute report run-check".split())
    q["execute"].add_argument("queue_id"); q["report"].add_argument("queue_id")
    q["run-check"].add_argument("--workspace", required=True); q["run-check"].add_argument("--name", required=True)
    art = group("artifact", "register update inspect verify openspec".split())
    art["register"].add_argument("--agent", required=True); art["register"].add_argument("--type", required=True)
    art["register"].add_argument("--root", required=True); art["register"].add_argument("--file", action="append", required=True)
    art["register"].add_argument("--factors", default="{}"); art["register"].add_argument("--risk", default="LOW")
    art["inspect"].add_argument("artifact_id"); art["verify"].add_argument("artifact_id")
    art["update"].add_argument("artifact_id"); art["update"].add_argument("--agent", required=True)
    art["update"].add_argument("--file", action="append", required=True)
    art["openspec"].add_argument("--root", default=".")
    appr = group("approval", "request vote inspect quorum".split())
    appr["request"].add_argument("--artifact", required=True); appr["request"].add_argument("--agent", required=True)
    appr["request"].add_argument("--policy", required=True)
    appr["request"].add_argument("--operation", required=True); appr["request"].add_argument("--scope", required=True)
    appr["vote"].add_argument("request_id"); appr["vote"].add_argument("--agent", required=True)
    appr["vote"].add_argument("--verdict", required=True)
    for name in ("inspect", "quorum"): appr[name].add_argument("request_id")
    ex = group("execution", "authorize validate".split())
    ex["authorize"].add_argument("--request", required=True); ex["authorize"].add_argument("--agent", required=True)
    ex["authorize"].add_argument("--operation", required=True); ex["authorize"].add_argument("--scope", required=True)
    ex["validate"].add_argument("authorization_id"); ex["validate"].add_argument("--agent", required=True)
    ex["validate"].add_argument("--operation", required=True); ex["validate"].add_argument("--scope", required=True)
    gov = group("governance", "status authority hierarchy".split())
    gov["authority"].add_argument("--category", required=True); gov["authority"].add_argument("--scope", required=True)
    gov["authority"].add_argument("--risk", default="LOW")
    dec = group("decision", "request inbox claim resolve inspect watch".split())
    dec["request"].add_argument("--session", required=True); dec["request"].add_argument("--category", required=True)
    dec["request"].add_argument("--scope", required=True); dec["request"].add_argument("--risk", default="LOW")
    dec["request"].add_argument("--context", required=True); dec["request"].add_argument("--task")
    dec["request"].add_argument("--deadline"); dec["request"].add_argument("--absence-policy", default="WAIT_INDEFINITELY")
    dec["inbox"].add_argument("--principal")
    dec["claim"].add_argument("decision_id"); dec["claim"].add_argument("--session", required=True)
    dec["resolve"].add_argument("decision_id"); dec["resolve"].add_argument("--session", required=True)
    dec["resolve"].add_argument("--outcome", required=True); dec["resolve"].add_argument("--context-hash", required=True)
    dec["resolve"].add_argument("--reason", required=True)
    dec["inspect"].add_argument("decision_id")

def execute(args, s: Storage):
    cmd, action = args.command, args.action
    if cmd == "workspace":
        from acp.workspace.manager import WorkspaceManager
        manager = WorkspaceManager(s, Path(args.repo) if action == "create" and args.repo else None)
        if action == "create": return manager.create(args.session, args.task, base=args.base,
                                                     root=Path(args.root) if args.root else None,
                                                     isolation=args.isolation, branch_kind=args.branch_kind)
        if action == "list": return manager.list()
        if action == "current": return manager.current()
        if action == "validate": return manager.validate(args.workspace_id, args.session)
        if action == "release": return manager.release(args.workspace_id, args.session)
    if cmd == "changeset":
        from acp.changesets.manifest import Manifests, resources
        from acp.changesets.impact_analyzer import compare
        m = Manifests(s)
        if action == "propose": return m.propose(args.session, args.task, args.workspace, args.objective,
                                                 json.loads(args.impact), args.breaking)
        if action == "list": return m.list()
        item = s.read(f"changesets/{args.changeset_id}.json")
        if action == "analyze": return compare(item, m.list())
        if action == "validate": return {"valid": resources(item["impact"]) == item["resources"], "changeset": item}
        if action == "expand": return m.expand(args.changeset_id, args.session, json.loads(args.impact))
    if cmd == "resource":
        from acp.locking.lease_manager import LeaseManager
        from acp.locking.resource_resolver import canonical
        if action in ("status", "validate"):
            try: return LeaseManager(s).status(args.resource)
            except ACPError as exc:
                if exc.code == 3: return {"resource": canonical(args.resource), "holders": {}}
                raise
        if action == "dependencies": return {"resource": canonical(args.resource), "overlaps": []}
    if cmd == "concurrency":
        from acp.changesets.impact_analyzer import compare
        from acp.locking.lease_manager import LeaseManager
        from acp.concurrency.controller import controlled_write
        if action == "status": return s.list("locks")
        if action == "check":
            item = s.read(f"changesets/{args.changeset_id}.json")
            return compare(item, s.list("changesets"))
        if action == "validate": return LeaseManager(s).validate(args.resource, args.session, args.fence)
        if action == "write": return controlled_write(s, args.workspace, args.changeset, args.file, args.expected_sha,
                                                     Path(args.content_file).read_bytes(), args.agent, args.fence)
    if cmd == "merge":
        from acp.integration.merge_queue import MergeQueue
        m = MergeQueue(s)
        if action == "enqueue": return m.enqueue(args.changeset, args.agent, args.target,
                                                 review_id=args.review, tests=args.test_report,
                                                 fences={k: int(v) for k, v in (x.split("=", 1) for x in (args.fence or []))},
                                                 authorization_id=args.authorization, change_id=args.change)
        if action == "status": return m.status(args.target)
        if action == "validate": return m.validate(args.queue_id)
        if action == "execute": return m.execute(args.queue_id, args.agent)
        if action == "submit-pr":
            from acp.git.azure_devops import AzureDevOps
            return m.submit_pr(args.queue_id, args.agent,
                               AzureDevOps(args.organization, args.project, args.repository))
        if action == "dequeue": raise ACPError("dequeue requires integration operator policy", 5)
    if cmd == "checkpoint":
        from acp.checkpoints.manager import Checkpoints
        from acp.checkpoints.recovery import dry_run, restore
        m = Checkpoints(s)
        if action == "create": return m.create(args.workspace, args.session, reason=args.reason)
        if action == "list": return m.list()
        if action == "inspect": return s.read(f"checkpoints/{args.checkpoint_id}.json")
        if action == "verify": return m.verify(args.checkpoint_id)
        if action == "restore": return restore(s, args.checkpoint_id, args.session) if args.apply else dry_run(s, args.checkpoint_id, args.session)
    if cmd == "quality-gate":
        from acp.integration.merge_queue import MergeQueue
        from acp.integration.test_runner import run
        if action in ("execute", "report"): return MergeQueue(s).validate(args.queue_id)
        if action == "run-check": return run(s, s.read(f"workspaces/{args.workspace}.json"), args.name)
    if cmd == "artifact":
        from acp.artifacts.registry import Artifacts
        from acp.artifacts.integrity import verify
        from acp.artifacts.openspec_adapter import discover
        if action == "register": return Artifacts(s).register(args.agent, args.type, Path(args.root), args.file,
                                                               factors=json.loads(args.factors), proposed_risk=args.risk)
        if action == "update": return Artifacts(s).update(args.artifact_id, args.agent, args.file)
        if action == "openspec": return discover(Path(args.root))
        item = s.read(f"artifacts/registry/{args.artifact_id}.json")
        if action == "inspect": return item
        if action == "verify": return {"valid": verify(Path(item["root"]), item["manifest"]), "artifact_id": args.artifact_id}
    if cmd == "approval":
        from acp.approvals.manager import Approvals
        from acp.approvals.quorum import evaluate
        m = Approvals(s)
        if action == "request": return m.request(args.artifact, args.agent, json.loads(args.policy),
                                                 operation=args.operation, scope=args.scope)
        if action == "vote": return m.vote(args.request_id, args.agent, args.verdict)
        item = s.read(f"approvals/requests/{args.request_id}.json")
        if action == "inspect": return item
        if action == "quorum": return evaluate(item["policy"], item["votes"], item["author_principal"])
    if cmd == "execution":
        from acp.execution.gate import ExecutionGate
        m = ExecutionGate(s)
        if action == "authorize": return m.authorize(args.request, args.agent, args.operation, args.scope)
        if action == "validate": return m.validate(args.authorization_id, args.agent, args.operation, args.scope)
    if cmd in ("governance", "decision"):
        from acp.governance.config import load
        config = load()
        if cmd == "governance":
            from acp.governance.authority import resolve
            from acp.governance.hierarchy import validate
            if action == "status": return {"mode": config["mode"], "version": config["version"]}
            if action == "authority": return resolve(config, args.category, args.scope, args.risk)
            if action == "hierarchy": validate(config.get("parents", {})); return config.get("parents", {})
        from acp.decisions.manager import Decisions
        from acp.core import identity
        m = Decisions(s, config)
        if action == "request": return m.request(args.session, args.category, args.scope, args.risk,
                                                 json.loads(args.context), task_id=args.task, deadline=args.deadline,
                                                 absence_policy=args.absence_policy)
        if action == "inbox":
            principal = args.principal or identity()
            if principal != identity(): raise ACPError("decision inbox belongs to another principal", 5)
            return m.inbox(principal)
        if action == "claim": return m.claim(args.decision_id, args.session)
        if action == "resolve": return m.resolve(args.decision_id, args.session, args.outcome,
                                                  args.context_hash, args.reason)
        if action == "inspect": return s.read(f"decisions/requests/{args.decision_id}.json")
        if action == "watch":
            from acp.decisions.watcher import tick
            return {"processed": tick(s), "pending": sum(x["state"] == "PENDING" for x in s.list("decisions/requests"))}
    raise ACPError("unimplemented ACCC/governance command", 2)
