#!/usr/bin/env python3
"""Copilot CLI hook adapter. Invocation supplies start/end."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acp.provider_hooks import handle
from acp.storage import ACPError

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("event", choices=["start", "end"])
    args = parser.parse_args()
    data = json.load(sys.stdin)
    sid = handle("COPILOT", data.get("sessionId") or data.get("session_id"), args.event,
                 data.get("source", "startup"))
    if args.event == "start":
        print(json.dumps({"additionalContext": f"ACP session {sid} ready. Consult ACP inbox and tasks before edits."}))
    else:
        print("{}")

if __name__ == "__main__":
    try: main()
    except (ACPError, ValueError, KeyError) as exc:
        print(f"ACP Copilot hook error: {exc}", file=sys.stderr)
        raise SystemExit(2)
