"""Development case command surface; protected integration stays fail closed."""
import json
from pathlib import Path
from acp.development_cases.manager import Cases
from acp.storage import ACPError, Storage


def register(group):
    c = group("case", "create register list inspect status validate member dependencies graph conflicts expand monitor progress report submit approve integrate suspend resume close recover".split())
    c["create"].add_argument("--agent", required=True)
    c["create"].add_argument("--id")
    c["create"].add_argument("--name", required=True)
    c["create"].add_argument("--description", default="")
    c["create"].add_argument("--acceptance", required=True)
    c["create"].add_argument("--resource", action="append")
    for action in ("inspect", "status", "validate", "member", "dependencies", "graph", "conflicts",
                   "expand", "monitor", "progress", "report", "submit", "approve", "integrate", "suspend", "resume", "close", "recover"):
        c[action].add_argument("case_id")
    c["member"].add_argument("operation", choices=["add", "remove", "list"])
    c["member"].add_argument("--agent")
    c["member"].add_argument("--principal")
    c["member"].add_argument("--role")
    c["dependencies"].add_argument("--agent")
    c["dependencies"].add_argument("--add")
    c["expand"].add_argument("--agent", required=True)
    c["expand"].add_argument("--resource", action="append", required=True)
    for action in ("submit", "approve", "suspend", "resume", "close", "recover"):
        c[action].add_argument("--agent", required=True)
    c["approve"].add_argument("--authorization", required=True)
    c["list"].add_argument("--project")
    c["register"].add_argument("--agent", required=True)
    c["register"].add_argument("--manifest", required=True)


def execute(args, s: Storage):
    cases = Cases(s)
    action = args.action
    if action == "create":
        return cases.create(args.agent, args.name, args.description, case_id=args.id,
                            acceptance=args.acceptance, resources=args.resource)
    if action == "register":
        path = Path(args.manifest)
        if not path.is_file() or path.is_symlink(): raise ACPError("case manifest missing or symlinked", 5)
        return cases.register(args.agent, json.loads(path.read_text()))
    if action == "list":
        from acp.core import identity
        return [{"case_id": x["case_id"], "name": x["name"], "state": x["state"],
                 "project": x["project"]} for x in s.list("development-cases/registry")
                if identity() in x["members"] and (not args.project or x["project"] == args.project)]
    if action in ("inspect", "status"):
        return cases.require_member(args.case_id)
    if action in ("validate", "monitor", "progress", "report"):
        return cases.report(args.case_id)
    if action == "member":
        record = cases.require_member(args.case_id)
        if args.operation == "list": return record["members"]
        if args.operation == "add":
            if not args.agent or not args.principal or not args.role:
                raise ACPError("--agent, --principal and --role required")
            return cases.add_member(args.case_id, args.agent, args.principal, args.role)
        raise ACPError("member removal requires reassignment policy", 5)
    if action == "dependencies":
        if args.add:
            if not args.agent: raise ACPError("--agent required")
            return cases.add_dependency(args.case_id, args.agent, args.add)
        return cases.require_member(args.case_id)["dependencies"]
    if action == "graph": return cases.graph(args.case_id)
    if action == "conflicts": return cases.conflicts(args.case_id)
    if action == "expand": return cases.expand_resources(args.case_id, args.agent, args.resource)
    if action == "submit": return cases.transition(args.case_id, args.agent, "PENDING_APPROVAL")
    if action == "approve":
        return cases.transition(args.case_id, args.agent, "APPROVED",
                                authorization_id=args.authorization)
    if action == "suspend": return cases.transition(args.case_id, args.agent, "SUSPENDED")
    if action == "resume": return cases.transition(args.case_id, args.agent, "IN_PROGRESS")
    raise ACPError("case operation requires approval, QA or Git integration", 5)
