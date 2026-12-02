"""Thread-simulated agents; results are not provider integration evidence."""
import concurrent.futures
import json
from pathlib import Path
import resource
import statistics
import sys
import tempfile
import time

from acp.core import Messenger, Registry, identity
from acp.storage import Storage

def run(count):
    with tempfile.TemporaryDirectory() as tmp:
        s = Storage(Path(tmp) / "acp"); s.init()
        agents = [Registry(s).register(identity(), "CUSTOM") for _ in range(count)]
        sink = agents[0]["agent_id"]
        def send(i):
            start = time.perf_counter()
            msg = Messenger(s).send(agents[i]["agent_id"], [sink], "QUERY", {"i": i})
            return time.perf_counter() - start, msg["message_id"]
        start = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
            results = list(pool.map(send, range(count)))
        elapsed = time.perf_counter() - start
        delivered = len(Messenger(s).inbox(sink))
        disk_bytes = sum(p.stat().st_size for p in s.root.rglob("*") if p.is_file())
        return {"simulated_agents": count, "messages": count, "delivered": delivered,
                "lost": count - delivered, "duplicate_ids": count - len({x[1] for x in results}),
                "elapsed_s": round(elapsed, 4), "publish_p50_ms": round(statistics.median(x[0] for x in results) * 1000, 2),
                "throughput_per_s": round(count / elapsed, 2),
                "max_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
                "storage_bytes": disk_bytes}

if __name__ == "__main__":
    print(json.dumps([run(n) for n in (2, 5, 10, 25, 50, 100)], indent=2))
