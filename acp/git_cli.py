"""Branch guardian CLI extension."""
from pathlib import Path

from acp.storage import ACPError, Storage

def register(g: dict):
    branch = g["branch"].add_subparsers(dest="git_subaction", required=True)
    for name in ("current", "validate", "policy", "inspect", "request-change"):
        p = branch.add_parser(name)
        if name in ("current", "validate", "inspect"): p.add_argument("--workspace", required=True)
        if name == "policy": p.add_argument("--repo", default=".")
        if name == "request-change": p.add_argument("--target", required=True)
    integrity = g["integrity"].add_subparsers(dest="git_subaction", required=True)
    for name in ("check", "audit"):
        integrity.add_parser(name).add_argument("--workspace", required=True)
    incident = g["incident"].add_subparsers(dest="git_subaction", required=True)
    incident.add_parser("list")
    incident.add_parser("inspect").add_argument("incident_id")
    incident.add_parser("resolve").add_argument("incident_id")
    for name in ("diff", "fetch", "sync"):
        g[name].add_argument("--workspace", required=True)
        g[name].add_argument("--session", required=True)
        if name != "diff": g[name].add_argument("--remote", required=True)

def execute(args, s: Storage):
    action = args.action
    if action == "branch":
        from acp.git.guardian import inspect, policy
        if args.git_subaction == "policy": return policy(Path(args.repo).resolve())
        if args.git_subaction == "request-change":
            raise ACPError("branch policy change requires administrative decision", 5)
        report = inspect(s, args.workspace)
        if args.git_subaction == "current": return report["observed"]
        return report
    if action == "integrity":
        from acp.git.guardian import inspect, monitor
        return inspect(s, args.workspace) if args.git_subaction == "check" else monitor(s, args.workspace)
    if action == "incident":
        if args.git_subaction == "list": return s.list("git/incidents")
        if args.git_subaction == "inspect": return s.read(f"git/incidents/{args.incident_id}.json")
        raise ACPError("incident resolution requires authorized recovery plan", 5)
    if action in ("diff", "fetch", "sync"):
        from acp.git.gateway import GitGateway
        gateway = GitGateway(s)
        if action == "diff": return gateway.diff(args.workspace, args.session)
        if action == "fetch": return gateway.fetch(args.workspace, args.session, args.remote)
        return gateway.sync_plan(args.workspace, args.session, args.remote)
    raise ACPError("unsupported Git guardian operation")
