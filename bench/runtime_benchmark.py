"""Local simulated-agent benchmark for persistent messaging and Project Watcher.

No LLM providers, extra OS users, NFS, SMB, or external hosts participate.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
from pathlib import Path
import platform
import resource
import statistics
import tempfile
import threading
import time
import uuid

from acp.core import Registry, identity
from acp.messaging.service import ReliableMessages
from acp.presence.service import Presence
from acp.storage import Storage, digest
from acp.watcher.service import Supervisor

TIERS = (2, 5, 10, 25, 50, 100)

def _resource() -> tuple[float, int, int, int]:
    value = resource.getrusage(resource.RUSAGE_SELF)
    return value.ru_utime + value.ru_stime, value.ru_maxrss, value.ru_inblock, value.ru_oublock

def _percentile(values: list[float], pct: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, max(0, math.ceil(len(values) * pct) - 1))]

def run(count: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="acp-benchmark-") as tmp:
        s = Storage(Path(tmp) / "state")
        doctor = s.init()
        if not doctor["safe_writes"]: raise RuntimeError("storage doctor rejected benchmark")
        reg = Registry(s)
        agents = [reg.register(identity(), "CUSTOM") for _ in range(count)]
        presence = Presence(s)
        for agent in agents: presence.online(agent["session_id"])
        m = ReliableMessages(s)
        principal = identity()
        counts = {"read": 0, "publish": 0, "replace": 0}
        count_lock = threading.Lock()
        originals = {name: getattr(s, name) for name in counts}
        for name in counts:
            def counted(*args, _name=name, **kwargs):
                with count_lock: counts[_name] += 1
                return originals[_name](*args, **kwargs)
            setattr(s, name, counted)
        before = _resource()
        def publish(agent):
            started = time.perf_counter()
            doc = m.send(agent["agent_id"], [{"type": "USER", "value": principal}],
                         "QUERY", {"benchmark": True, "agent": agent["agent_id"]})
            return doc["message_id"], (time.perf_counter() - started) * 1000, time.perf_counter()
        start = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
            sent = list(pool.map(publish, agents))
        publish_end = time.perf_counter()
        inbox = m.inbox(agents[0]["agent_id"])
        visible_at = time.perf_counter()
        after_publish = _resource()
        for name, method in originals.items(): setattr(s, name, method)
        seen = {doc["message_id"] for doc in inbox}
        published = {x[0] for x in sent}
        # Leave all agents offline. No sender or receiver is required by the
        # project-level reconciliation that follows.
        for agent in agents:
            reg.unregister(agent["agent_id"])
            presence.offline(agent["session_id"])
        # Simulate interruption after the canonical message was published but
        # before its route pointer was committed.
        interrupted = s.read(f"messages/records/{sent[0][0]}.json")
        interrupted["message_id"] = str(uuid.uuid4())
        interrupted["idempotency_key"] = str(uuid.uuid4())
        interrupted["sha256"] = digest({k: v for k, v in interrupted.items() if k != "sha256"})
        s.publish(f"messages/records/{interrupted['message_id']}.json", interrupted)
        watcher_started = time.perf_counter()
        watcher = Supervisor(s, scope="project").run(once=True)
        watcher_ms = (time.perf_counter() - watcher_started) * 1000
        recovery = m.reconcile()
        files = [p for p in s.root.rglob("*") if p.is_file()]
        latencies = [x[1] for x in sent]
        visibility = [(visible_at - x[2]) * 1000 for x in sent]
        rss = after_publish[1] * (1 if platform.system() == "Darwin" else 1024)
        return {"simulated_agents": count, "mode": "threads_one_os_principal",
                "messages": count, "visible": len(published & seen),
                "lost": len(published - seen), "duplicate_ids": count - len(published),
                "publish_wall_ms": round((publish_end - start) * 1000, 2),
                "publish_p50_ms": round(statistics.median(latencies), 2),
                "publish_p95_ms": round(_percentile(latencies, .95), 2),
                "batch_visibility_p50_ms": round(statistics.median(visibility), 2),
                "batch_visibility_p95_ms": round(_percentile(visibility, .95), 2),
                "throughput_messages_s": round(count / (publish_end - start), 2),
                "cpu_seconds_publish_and_inbox": round(after_publish[0] - before[0], 4),
                "process_max_rss_bytes_cumulative": rss,
                "os_block_reads": after_publish[2] - before[2],
                "os_block_writes": after_publish[3] - before[3],
                "logical_storage_reads": counts["read"],
                "logical_storage_publishes": counts["publish"],
                "logical_storage_replaces": counts["replace"],
                "storage_files_after_watch": len(files),
                "storage_bytes_after_watch": sum(p.stat().st_size for p in files),
                "project_watcher_once_ms": round(watcher_ms, 2),
                "offline_canonical_messages_including_injected": watcher["summary"]["canonical_messages"],
                "recovery_repaired_routes": watcher["summary"]["repaired_routes"],
                "routes_missing_after_recovery": recovery["repaired_routes"],
                "filesystem": doctor["filesystem"], "platform": doctor["platform"]}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = {"benchmark": "acp-runtime-local-v1", "measured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "python": platform.python_version(), "host_platform": platform.platform(),
              "tiers": [run(n) for n in TIERS]}
    raw = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(raw)
    print(raw, end="")

if __name__ == "__main__": main()
