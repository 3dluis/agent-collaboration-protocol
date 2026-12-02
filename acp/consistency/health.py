"""Observed control-plane health; protected ACP gates require a live coordinator."""
from __future__ import annotations

import os
import socket
import time

from acp.storage import ACPError, Storage


def inspect(s: Storage, *, watcher_max_age: float = 90) -> dict:
    if watcher_max_age <= 0: raise ACPError("invalid watcher timeout")
    try: doctor = s.doctor()
    except (ACPError, OSError) as exc:
        return {"state": "COORDINATION_LOST", "reasons": ["storage unavailable: " + str(exc)],
                "watcher": None}
    if not doctor["safe_writes"]:
        return {"state": "READ_ONLY", "reasons": doctor["problems"], "watcher": None,
                "storage": doctor}
    try: watcher = s.read("watchers/project.json")
    except (ACPError, OSError) as exc:
        if isinstance(exc, ACPError) and exc.code == 3:
            watcher = None
        else:
            return {"state": "COORDINATION_LOST", "reasons": ["watcher state unavailable: " + str(exc)],
                    "watcher": None, "storage": doctor}
    if not watcher:
        return {"state": "COORDINATION_LOST", "reasons": ["project watcher absent"],
                "watcher": None, "storage": doctor}
    reasons = []
    if watcher.get("state") != "RUNNING": reasons.append("project watcher not running")
    age = time.time() - watcher.get("heartbeat_epoch", 0)
    if age < -30: reasons.append("watcher clock ahead")
    if age > watcher_max_age: reasons.append("project watcher heartbeat expired")
    if watcher.get("host") == socket.gethostname() and isinstance(watcher.get("pid"), int):
        if watcher["pid"] <= 0: reasons.append("invalid watcher process ID")
        else:
            try: os.kill(watcher["pid"], 0)
            except ProcessLookupError: reasons.append("project watcher process absent")
            except PermissionError: pass
    if reasons:
        return {"state": "COORDINATION_LOST", "reasons": reasons,
                "watcher": watcher, "storage": doctor}
    fs = doctor.get("filesystem", "unknown").lower()
    if fs in ("unknown", "nfs", "nfs4", "smb", "smbfs", "cifs", "fuse.sshfs"):
        return {"state": "DEGRADED", "reasons": ["distributed lock semantics unverified for " + fs],
                "watcher": watcher, "storage": doctor}
    return {"state": "HEALTHY", "reasons": [], "watcher": watcher, "storage": doctor}


def require_healthy(s: Storage, *, watcher_max_age: float = 90) -> dict:
    report = inspect(s, watcher_max_age=watcher_max_age)
    if report["state"] != "HEALTHY":
        raise ACPError("control plane unavailable: " + ", ".join(report["reasons"]), 4)
    return report
