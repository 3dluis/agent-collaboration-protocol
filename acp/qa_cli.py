"""CLI for role authorization, QA, and declarative AI resources."""
import json
from pathlib import Path

from acp.storage import ACPError, Storage

def register(group):
    role = group("role", "catalog check".split())
    role["check"].add_argument("--session", required=True)
    role["check"].add_argument("--action", dest="permission_action", required=True)
    role["check"].add_argument("--root", default=".")
    role["check"].add_argument("--path")
    qa = group("qa", "discover run".split())
    qa["discover"].add_argument("--root", default=".")
    qa["run"].add_argument("--agent", required=True)
    qa["run"].add_argument("--root", default=".")
    qa["run"].add_argument("--framework", required=True)
    qa["run"].add_argument("--selector", default="")
    qa["run"].add_argument("--task")
    quality = group("quality", "ready done".split())
    for name in quality: quality[name].add_argument("task_id")
    defect = group("defect", "create list inspect transition".split())
    defect["create"].add_argument("--agent", required=True)
    for field in ("title", "expected", "actual"): defect["create"].add_argument("--" + field, required=True)
    defect["create"].add_argument("--task"); defect["create"].add_argument("--assignee")
    defect["inspect"].add_argument("defect_id")
    defect["transition"].add_argument("defect_id"); defect["transition"].add_argument("--agent", required=True)
    defect["transition"].add_argument("--state", required=True); defect["transition"].add_argument("--note", default="")
    trace = group("trace", "link query gaps".split())
    trace["link"].add_argument("--agent", required=True)
    for field in ("source-kind", "source-id", "target-kind", "target-id", "relation"):
        trace["link"].add_argument("--" + field, required=True)
    trace["query"].add_argument("kind"); trace["query"].add_argument("identifier")
    handoff = group("handoff", "propose accept inspect".split())
    handoff["propose"].add_argument("--task", required=True)
    handoff["propose"].add_argument("--source", required=True)
    handoff["propose"].add_argument("--target", required=True)
    handoff["propose"].add_argument("--checkpoint", required=True)
    handoff["propose"].add_argument("--note", default="")
    for name in ("accept", "inspect"): handoff[name].add_argument("handoff_id")
    handoff["accept"].add_argument("--agent", required=True)
    cert = group("certification", "request certify validate inspect".split())
    cert["request"].add_argument("--agent", required=True); cert["request"].add_argument("--task", required=True)
    cert["request"].add_argument("--commit", required=True); cert["request"].add_argument("--run", action="append", required=True)
    for name in ("certify", "validate", "inspect"): cert[name].add_argument("certification_id")
    cert["certify"].add_argument("--agent", required=True); cert["certify"].add_argument("--repo", default=".")
    cert["validate"].add_argument("--repo", default=".")
    ai = group("ai-resource", "propose list inspect dependencies publish revoke".split())
    ai["propose"].add_argument("--agent", required=True); ai["propose"].add_argument("--file", required=True)
    ai["list"].add_argument("--kind"); ai["list"].add_argument("--name"); ai["list"].add_argument("--state")
    for name in ("inspect", "dependencies", "publish", "revoke"): ai[name].add_argument("resource_id")
    ai["publish"].add_argument("--agent", required=True); ai["publish"].add_argument("--authorization", required=True)
    ai["revoke"].add_argument("--agent", required=True)
    ai["revoke"].add_argument("--authorization", required=True)
    ai["revoke"].add_argument("--reason", required=True)
    pins = group("ai-pin", "create inspect validate check-use".split())
    for item in pins.values():
        item.add_argument("--session", required=True); item.add_argument("--repo", default=".")
    pins["create"].add_argument("--resource", action="append", required=True)
    pins["validate"].add_argument("--resource")
    pins["check-use"].add_argument("resource_id")
    pins["check-use"].add_argument("--permission-action", choices=["READ", "EXECUTE"], default="READ")
    guard = group("guardrail", "list inspect effective coverage drift evaluate exception-request exception-list".split())
    guard["inspect"].add_argument("guardrail_id")
    guard["effective"].add_argument("--category")
    guard["evaluate"].add_argument("guardrail_id")
    guard["evaluate"].add_argument("--context", required=True)
    guard["exception-request"].add_argument("guardrail_id")
    guard["exception-request"].add_argument("--session", required=True)
    guard["exception-request"].add_argument("--operation", required=True)
    guard["exception-request"].add_argument("--resource", required=True)
    guard["exception-request"].add_argument("--reason", required=True)

def execute(args, s: Storage):
    if args.command == "ai-pin":
        from acp.ai.pinning import ResourcePins
        pins = ResourcePins(s, Path(args.repo))
        if args.action == "create": return pins.pin(args.session, args.resource)
        if args.action == "inspect": return pins.inspect(args.session)
        if args.action == "validate": return pins.validate(args.session, args.resource)
        return pins.check_use(args.session, args.resource_id, args.permission_action)
    if args.command == "role":
        from acp.roles.access import CATALOG, authorize
        if args.action == "catalog": return sorted(CATALOG)
        return authorize(s, args.session, args.permission_action.upper(), Path(args.root), args.path)
    if args.command == "qa":
        from acp.qa.tests import discover, run
        if args.action == "discover": return discover(Path(args.root))
        return run(s, args.agent, Path(args.root), args.framework, args.selector, task_id=args.task)
    if args.command == "defect":
        from acp.qa.defects import Defects
        d = Defects(s)
        if args.action == "create": return d.create(args.agent, args.title, args.expected, args.actual,
                                                     task_id=args.task, assignee=args.assignee)
        if args.action == "list": return s.list("defects")
        if args.action == "inspect": return s.read(f"defects/{args.defect_id}.json")
        return d.transition(args.defect_id, args.agent, args.state, note=args.note)
    if args.command == "quality":
        from acp.qa.gates import check
        return check(s, s.read(f"tasks/{args.task_id}.json"), args.action)
    if args.command == "trace":
        from acp.qa.traceability import Traceability
        m = Traceability(s)
        if args.action == "link": return m.link(args.agent, args.source_kind, args.source_id,
                                                   args.target_kind, args.target_id, args.relation)
        if args.action == "query": return m.query(args.kind, args.identifier)
        return m.gaps()
    if args.command == "handoff":
        from acp.qa.handoff import Handoffs
        m = Handoffs(s)
        if args.action == "propose": return m.propose(args.task, args.source, args.target, args.checkpoint, args.note)
        if args.action == "accept": return m.accept(args.handoff_id, args.agent)
        return s.read(f"handoffs/{args.handoff_id}.json")
    if args.command == "certification":
        from acp.qa.certification import Certifications
        m = Certifications(s)
        if args.action == "request": return m.request(args.agent, args.task, args.commit, args.run)
        if args.action == "certify": return m.certify(args.certification_id, args.agent, Path(args.repo))
        if args.action == "validate": return m.validate(args.certification_id, Path(args.repo))
        return s.read(f"qa/certifications/{args.certification_id}.json")
    if args.command == "ai-resource":
        from acp.ai.resources import AIResources
        a = AIResources(s)
        if args.action == "propose": return a.propose(args.agent, json.loads(Path(args.file).read_text()))
        if args.action == "list": return a.list(kind=args.kind, name=args.name, state=args.state)
        if args.action == "inspect": return a.inspect(args.resource_id)
        if args.action == "dependencies": return a.dependencies(args.resource_id)
        if args.action == "revoke":
            return a.revoke(args.resource_id, args.agent, args.authorization, args.reason)
        if args.action == "publish": return a.publish(args.resource_id, args.agent, args.authorization)
    if args.command == "guardrail":
        from acp.guardrails import effective
        from acp import guardrail_registry
        from acp.ai.resources import repo_root
        directory = repo_root() / ".ai/guardrails"
        path = directory / "catalog.json"
        if not path.exists(): raise ACPError("guardrail catalog not initialized", 3)
        items = json.loads(path.read_text())["guardrails"]
        if args.action == "list": return items
        if args.action == "effective": return effective(items, category=args.category)
        if args.action == "coverage": return guardrail_registry.coverage(directory)
        if args.action == "drift": return guardrail_registry.drift(directory)
        if args.action == "evaluate":
            return guardrail_registry.evaluate(s, directory, args.guardrail_id, json.loads(args.context))
        if args.action == "exception-request":
            return guardrail_registry.request_exception(s, directory, args.guardrail_id,
                   args.session, args.operation, args.resource, args.reason)
        if args.action == "exception-list": return s.list("guardrails/exceptions")
        item = next((x for x in items if x["id"] == args.guardrail_id), None)
        if item is None: raise ACPError("guardrail not found", 3)
        return item
    raise ACPError("unsupported QA/AI resource command")
