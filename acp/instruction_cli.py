"""Instruction CLI; text is data and never executed."""
import json
from acp.instructions.manager import Instructions
from acp.storage import ACPError

def register(group):
    i = group("instruction", "create send inbox effective acknowledge revoke inspect".split())
    i["create"].add_argument("--sender", required=True)
    i["create"].add_argument("--to-user", action="append")
    i["create"].add_argument("--to-session", action="append")
    i["create"].add_argument("--type", default="GENERAL_INSTRUCTION")
    i["create"].add_argument("--mode", default="ADVISORY")
    i["create"].add_argument("--subject", required=True)
    i["create"].add_argument("--description", required=True)
    i["create"].add_argument("--payload", default="{}")
    i["create"].add_argument("--scope", default="")
    i["create"].add_argument("--validity", default="UNTIL_REVOKED")
    i["create"].add_argument("--expires-at")
    i["create"].add_argument("--evidence-required", action="store_true")
    for action in ("send", "revoke"):
        i[action].add_argument("instruction_id"); i[action].add_argument("--sender", required=True)
    i["revoke"].add_argument("--reason", required=True)
    for action in ("inbox", "effective"): i[action].add_argument("session_id")
    i["acknowledge"].add_argument("instruction_id")
    i["acknowledge"].add_argument("--session", required=True)
    i["acknowledge"].add_argument("--stage", required=True)
    i["acknowledge"].add_argument("--evidence")
    i["inspect"].add_argument("instruction_id")
    i["inspect"].add_argument("--session", required=True)

def execute(args, s):
    from acp.core import identity
    m = Instructions(s)
    if args.action == "create":
        recipients = ([{"type": "USER", "value": x} for x in args.to_user or []]
                      + [{"type": "SESSION", "value": x} for x in args.to_session or []])
        return m.create(args.sender, recipients, args.type, args.mode, args.subject,
                        args.description, payload=json.loads(args.payload), scope=args.scope,
                        validity=args.validity, expires_at=args.expires_at,
                        evidence_required=args.evidence_required)
    if args.action == "send": return m.send(args.instruction_id, args.sender)
    if args.action == "revoke": return m.revoke(args.instruction_id, args.sender, args.reason)
    if args.action == "inbox": return m.inbox(args.session_id)
    if args.action == "effective": return m.effective(args.session_id)
    if args.action == "acknowledge":
        return m.acknowledge(args.instruction_id, args.session, args.stage, args.evidence)
    if args.action == "inspect":
        doc, state = m._read(args.instruction_id)
        if (doc["sender_principal"] != identity() and args.instruction_id not in
                {x["instruction_id"] for x in m.inbox(args.session)}):
            raise ACPError("instruction inspection denied", 5)
        return {"instruction": doc, "state": state}
    raise ACPError("unknown instruction command")
