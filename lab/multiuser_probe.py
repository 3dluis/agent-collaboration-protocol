"""Run this process under a real OS account; never impersonate one with USER/HOME."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from acp.core import identity
from acp.messaging.service import ReliableMessages
from acp.sessions.bootstrap import start
from acp.storage import ACPError, Storage


def run() -> dict:
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent-type", choices=("CODEX", "CLAUDE", "COPILOT"), required=True)
    parser.add_argument("--project", default="lab")
    parser.add_argument("--recipient-principal")
    parser.add_argument("--expect-sender-principal")
    args = parser.parse_args()
    if not os.getenv("ACP_HOME") or not Path(os.environ["ACP_HOME"]).is_absolute():
        raise ACPError("set absolute ACP_HOME for the lab")
    s = Storage()
    report = s.doctor()
    if not report["safe_writes"]:
        raise ACPError("storage doctor rejected lab: " + ", ".join(report["problems"]), 4)
    current = start(s, args.agent_type, project=args.project)
    session = s.read(f"sessions/{current['session_id']}.json")
    agent_id = session["agent_id"]
    result = {"principal": identity(), "session_id": session["session_id"],
              "agent_type": args.agent_type, "pid": os.getpid(),
              "storage": report["filesystem"], "inbox_count": 0}
    if args.recipient_principal:
        message = ReliableMessages(s).send(agent_id,
            [{"type": "USER", "value": args.recipient_principal}],
            "LAB_CROSS_USER", {"sender_principal": identity()},
            idempotency_key=f"lab-{session['session_id']}")
        result["sent_message_id"] = message["message_id"]
    inbox = ReliableMessages(s).inbox(agent_id)
    result["inbox_count"] = len(inbox)
    if args.expect_sender_principal:
        matching = [item for item in inbox if item["message_type"] == "LAB_CROSS_USER"
                    and item["sender_principal"] == args.expect_sender_principal]
        if not matching: raise ACPError("expected cross-user message absent", 3)
        result["received_message_id"] = matching[0]["message_id"]
    if session["principal"] != identity():
        raise ACPError("session OS principal differs", 5)
    return result


if __name__ == "__main__":
    try:
        print(json.dumps({"ok": True, **run()}, sort_keys=True))
    except ACPError as exc:
        print(json.dumps({"ok": False, "error": str(exc), "code": exc.code}), file=sys.stderr)
        raise SystemExit(exc.code)
