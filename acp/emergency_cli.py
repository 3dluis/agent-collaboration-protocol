"""Emergency change CLI."""
import json

from acp.storage import ACPError, Storage

def register(group):
    change = group("change", "classify create workspace list inspect transition evidence preempt resume quality defer complete-deferred post-review propagation".split())
    for name in ("classify", "create"):
        change[name].add_argument("--type", required=True)
        change[name].add_argument("--factors", default="{}")
        change[name].add_argument("--risk", default="LOW")
        change[name].add_argument("--urgency", default="NORMAL")
        change[name].add_argument("--environment", default="development")
    change["create"].add_argument("--agent", required=True)
    for field in ("title", "description", "impact", "acceptance"):
        change["create"].add_argument("--" + field, required=True)
    change["create"].add_argument("--incident"); change["create"].add_argument("--base-ref")
    change["create"].add_argument("--repo", default=".")
    change["workspace"].add_argument("change_id")
    change["workspace"].add_argument("--agent", required=True)
    change["workspace"].add_argument("--repo", default=".")
    change["workspace"].add_argument("--root")
    change["workspace"].add_argument("--isolation", choices=["auto", "worktree", "clone"], default="auto")
    for name in ("inspect", "transition", "evidence", "quality", "defer", "complete-deferred", "post-review", "propagation"):
        change[name].add_argument("change_id")
    change["transition"].add_argument("--agent", required=True)
    change["transition"].add_argument("--state", required=True)
    change["evidence"].add_argument("--agent", required=True)
    change["evidence"].add_argument("--workspace", required=True)
    change["evidence"].add_argument("--run", action="append")
    change["evidence"].add_argument("--review")
    change["evidence"].add_argument("--certification")
    change["evidence"].add_argument("--authorization")
    change["evidence"].add_argument("--rollback-plan", default="")
    change["preempt"].add_argument("--task", required=True)
    change["preempt"].add_argument("--agent", required=True)
    change["preempt"].add_argument("--workspace", required=True)
    change["preempt"].add_argument("--release", action="append")
    change["resume"].add_argument("preemption_id")
    change["resume"].add_argument("--agent", required=True)
    change["defer"].add_argument("--agent", required=True)
    for field in ("check", "reason", "deadline", "authorization"):
        change["defer"].add_argument("--" + field, required=True)
    change["complete-deferred"].add_argument("--agent", required=True)
    change["complete-deferred"].add_argument("--check", required=True)
    change["complete-deferred"].add_argument("--run", required=True)
    change["post-review"].add_argument("--agent", required=True)
    for field in ("cause", "impact", "lessons"):
        change["post-review"].add_argument("--" + field, required=True)
    change["post-review"].add_argument("--action", dest="followup_actions", action="append", default=[])
    change["propagation"].add_argument("--agent", required=True)
    change["propagation"].add_argument("--repo", default=".")
    change["propagation"].add_argument("--target", required=True)
    incident = group("incident", "create list inspect".split())
    incident["create"].add_argument("--agent", required=True)
    incident["create"].add_argument("--title", required=True)
    incident["create"].add_argument("--impact", required=True)
    incident["create"].add_argument("--severity", required=True)
    incident["create"].add_argument("--environment", default="development")
    incident["inspect"].add_argument("incident_id")
    glass = group("break-glass", "request inspect activate validate revoke".split())
    glass["request"].add_argument("--agent", required=True)
    for field in ("incident", "operation", "scope", "reason"):
        glass["request"].add_argument("--" + field, required=True)
    glass["request"].add_argument("--guardrail", action="append", default=[])
    for name in ("inspect", "activate", "validate", "revoke"): glass[name].add_argument("request_id")
    glass["activate"].add_argument("--agent", required=True)
    glass["activate"].add_argument("--authorization", required=True)
    glass["validate"].add_argument("--agent", required=True)
    glass["validate"].add_argument("--operation", required=True)
    glass["validate"].add_argument("--scope", required=True)
    glass["revoke"].add_argument("--agent", required=True)

def execute(args, s: Storage):
    from acp.emergency.manager import Changes
    from acp.emergency.classification import classify
    from acp.emergency.preemption import Preemptions
    action = args.action
    if action == "classify":
        return classify(args.type, json.loads(args.factors), args.risk, args.urgency,
                        environment=args.environment)
    manager = Changes(s)
    if action == "create":
        return manager.create(args.agent, args.type, args.title, args.description, args.impact,
                              args.acceptance, incident_id=args.incident, base_ref=args.base_ref,
                              factors=json.loads(args.factors), risk=args.risk, urgency=args.urgency,
                              environment=args.environment, repo=__import__("pathlib").Path(args.repo))
    if action == "list": return s.list("changes/records")
    if action == "workspace":
        from pathlib import Path
        return manager.workspace(args.change_id, args.agent, Path(args.repo),
                                 Path(args.root) if args.root else None, args.isolation)
    if action == "inspect": return s.read(f"changes/records/{args.change_id}.json")
    if action == "transition": return manager.transition(args.change_id, args.agent, args.state)
    if action == "evidence":
        return manager.evidence(args.change_id, args.agent, args.workspace, run_ids=args.run,
                                review_id=args.review, certification_id=args.certification,
                                authorization_id=args.authorization, rollback_plan=args.rollback_plan)
    if action == "quality":
        from acp.emergency.quality import report
        return report(s, s.read(f"changes/records/{args.change_id}.json"))
    if action == "preempt":
        return Preemptions(s).suspend(args.task, args.agent, args.workspace, args.release)
    if action == "resume": return Preemptions(s).resume(args.preemption_id, args.agent)
    if action == "defer": return manager.defer_check(args.change_id, args.agent, args.check,
                                                      args.reason, args.deadline, args.authorization)
    if action == "complete-deferred": return manager.complete_deferred(args.change_id, args.agent,
                                                                         args.check, args.run)
    if action == "post-review":
        from acp.emergency.incidents import Incidents
        return Incidents(s).review(args.change_id, args.agent, cause=args.cause,
                                   impact=args.impact, lessons=args.lessons, actions=args.followup_actions)
    if action == "propagation":
        from pathlib import Path
        from acp.emergency.propagation import Propagation
        return Propagation(s).plan(args.change_id, args.agent, Path(args.repo), args.target)
    raise ACPError("invalid emergency action")

def execute_other(args, s: Storage):
    if args.command == "incident":
        from acp.emergency.incidents import Incidents
        if args.action == "create": return Incidents(s).create(args.agent, args.title, args.impact,
                                                               args.severity, args.environment)
        if args.action == "list": return s.list("changes/incidents")
        return s.read(f"changes/incidents/{args.incident_id}.json")
    if args.command == "break-glass":
        from acp.emergency.break_glass import BreakGlass
        m = BreakGlass(s)
        if args.action == "request": return m.request(args.agent, args.incident, args.operation,
                                                       args.scope, args.reason, args.guardrail)
        if args.action == "inspect": return s.read(f"changes/break-glass/{args.request_id}.json")
        if args.action == "activate": return m.activate(args.request_id, args.agent, args.authorization)
        if args.action == "validate": return m.validate(args.request_id, args.agent, args.operation, args.scope)
        if args.action == "revoke": return m.revoke(args.request_id, args.agent)
    raise ACPError("invalid emergency command")
