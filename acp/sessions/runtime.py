import os
import socket
import uuid

def instance() -> dict:
    return {"instance_id": str(uuid.uuid4()), "pid": os.getpid(), "host": socket.gethostname(),
            "terminal": os.ttyname(0) if os.isatty(0) else None}
