"""Multi-process publication benchmark with simulated agents on local storage."""
from __future__ import annotations

import concurrent.futures
import json
import math
from pathlib import Path
import platform
import statistics
import tempfile
import time

from acp.core import Registry, identity
from acp.messaging.service import ReliableMessages
from acp.storage import Storage

TIERS = (2, 5, 10, 25, 50, 100)

def _send(item: tuple[str, str, str]):
    root, agent_id, principal = item
    started = time.perf_counter()
    doc = ReliableMessages(Storage(Path(root))).send(agent_id,
            [{"type": "USER", "value": principal}], "QUERY", {"process_benchmark": True})
    return doc["message_id"], (time.perf_counter() - started) * 1000

def run(count: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="acp-process-bench-") as tmp:
        s = Storage(Path(tmp) / "state"); doctor = s.init()
        agents = [Registry(s).register(identity(), "CUSTOM") for _ in range(count)]
        workers = min(count, 8)
        inputs = [(str(s.root), agent["agent_id"], identity()) for agent in agents]
        with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
            # Prime workers before timing: process startup is reported separately.
            warm_started = time.perf_counter()
            list(pool.map(_identity, range(workers)))
            startup_ms = (time.perf_counter() - warm_started) * 1000
            started = time.perf_counter()
            results = list(pool.map(_send, inputs))
            elapsed = time.perf_counter() - started
        inbox = ReliableMessages(s).inbox(agents[0]["agent_id"])
        ids = {x[0] for x in results}
        seen = {m["message_id"] for m in inbox}
        latencies = sorted(x[1] for x in results)
        return {"simulated_agents": count, "max_worker_processes": workers,
                "messages": count, "visible": len(ids & seen), "lost": len(ids - seen),
                "duplicate_ids": count - len(ids), "worker_startup_ms": round(startup_ms, 2),
                "publish_wall_ms": round(elapsed * 1000, 2),
                "publish_p50_ms": round(statistics.median(latencies), 2),
                "publish_p95_ms": round(latencies[min(count - 1, math.ceil(count * .95) - 1)], 2),
                "throughput_messages_s": round(count / elapsed, 2),
                "filesystem": doctor["filesystem"], "platform": doctor["platform"]}

def _identity(value): return value

if __name__ == "__main__":
    result = {"benchmark": "acp-process-local-v1",
              "measured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "python": platform.python_version(), "host_platform": platform.platform(),
              "tiers": [run(n) for n in TIERS]}
    output = Path("docs/acp/process-benchmark-results.json")
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
