import re
import uuid

from .agent_identity import normalize

def generate(user: str, agent_type: str) -> str:
    safe_user = re.sub(r"[^A-Za-z0-9_]", "_", user)
    return f"{safe_user}-{normalize(agent_type)}-{uuid.uuid4().hex}"

def short(full_id: str, length: int = 12) -> str:
    return full_id.rsplit("-", 1)[-1][:length]
