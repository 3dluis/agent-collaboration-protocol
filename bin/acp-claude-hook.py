#!/usr/bin/env python3
"""Claude Code hook adapter. Reads documented hook JSON from stdin."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from acp.provider_hooks import handle
from acp.storage import ACPError

def main():
    data = json.load(sys.stdin)
    kind = data.get("hook_event_name")
    if kind not in ("SessionStart", "SessionEnd"):
        raise ACPError("unsupported Claude hook event")
    sid = handle("CLAUDE", data.get("session_id"), "start" if kind == "SessionStart" else "end",
                 data.get("source", "startup"))
    if kind == "SessionStart":
        if os.getenv("CLAUDE_ENV_FILE"):
            with open(os.environ["CLAUDE_ENV_FILE"], "a") as f:
                f.write(f"export ACP_SESSION_ID={sid}\n")
        print(f"ACP session {sid} ready; consult inbox and tasks before editing.")

if __name__ == "__main__":
    try:
        main()
    except (ACPError, ValueError, KeyError) as exc:
        print(f"ACP hook error: {exc}", file=sys.stderr)
        raise SystemExit(2)
