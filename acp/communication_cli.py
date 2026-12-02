"""Persistent message and presence command surface."""
import json
import time

from acp.messaging.service import ReliableMessages
from acp.presence.service import Presence
from acp.storage import ACPError

def register(group):
    c = group("communication", "send inbox claim ack wait reconcile".split())
    c["send"].add_argument("--sender", required=True)
    c["send"].add_argument("--to-user")
    c["send"].add_argument("--to-session")
    c["send"].add_argument("--to-role")
    c["send"].add_argument("--to-team")
    c["send"].add_argument("--to-project")
    c["send"].add_argument("--to-case")
    c["send"].add_argument("--type", required=True)
    c["send"].add_argument("--payload", required=True)
    c["send"].add_argument("--priority", default="P3")
    c["send"].add_argument("--delivery", choices=["ALL", "ONE"], default="ALL")
    c["send"].add_argument("--idempotency-key")
    for name in ("inbox", "claim", "ack", "wait"):
        c[name].add_argument("agent_id")
    for name in ("claim", "ack"): c[name].add_argument("message_id")
    c["ack"].add_argument("--stage", required=True)
    c["wait"].add_argument("--timeout", type=int, default=30)
    p = group("presence", "list inspect reconcile".split())
    p["inspect"].add_argument("session_id")
    for key in ("principal", "project", "team", "role", "agent-type", "availability", "health"):
        p["list"].add_argument("--" + key)
    a = group("availability", ["set"])
    a["set"].add_argument("session_id"); a["set"].add_argument("value")
    a["set"].add_argument("--capacity", type=int)
    u = group("human-availability", "show set".split())
    u["set"].add_argument("value")
    h = group("heartbeat", ["send"])
    h["send"].add_argument("session_id"); h["send"].add_argument("--runtime-id", required=True)
    h["send"].add_argument("--activity"); h["send"].add_argument("--progress", action="store_true")
    group("notification", ["inbox"])
    e = group("event", ["replay"])
    e["replay"].add_argument("session_id")
    e["replay"].add_argument("--advance", action="store_true")
    e["replay"].add_argument("--limit", type=int, default=100)

def execute(args, s):
    action = args.action
    if args.command == "communication":
        m = ReliableMessages(s)
        if action == "send":
            selectors = [{"type": k.upper(), "value": getattr(args, "to_" + k)}
                         for k in ("user", "session", "role", "team", "project", "case")
                         if getattr(args, "to_" + k)]
            return m.send(args.sender, selectors, args.type, json.loads(args.payload),
                          priority=args.priority, delivery=args.delivery,
                          idempotency_key=args.idempotency_key)
        if action == "inbox": return m.inbox(args.agent_id)
        if action == "claim": return m.claim(args.agent_id, args.message_id)
        if action == "ack": return m.acknowledge(args.agent_id, args.message_id, args.stage)
        if action == "reconcile": return m.reconcile()
        if action == "wait":
            end = time.monotonic() + args.timeout
            while time.monotonic() < end:
                found = m.inbox(args.agent_id)
                if found: return found
                time.sleep(.25)
            return []
    p = Presence(s)
    if args.command == "notification": return p.notifications()
    if args.command == "event":
        from acp.events.replay import replay
        return replay(s, args.session_id, advance=args.advance, limit=args.limit)
    if args.command == "human-availability":
        return p.user_availability(args.value if action == "set" else None)
    if args.command == "presence":
        if action == "list":
            filters = {k.replace("_", "-"): v for k, v in vars(args).items() if v and k in
                       ("principal", "project", "team", "role", "agent_type", "availability", "health")}
            filters["agent_type"] = filters.pop("agent-type", None)
            return p.list(**filters)
        if action == "inspect":
            return next((x for x in p.list() if x["session_id"] == args.session_id), None)
        if action == "reconcile": return p.reconcile()
    if args.command == "availability": return p.availability(args.session_id, args.value, capacity=args.capacity)
    if args.command == "heartbeat": return p.heartbeat(args.session_id, args.runtime_id,
                                                           activity=args.activity, progress=args.progress)
    raise ACPError("unknown communication command")
