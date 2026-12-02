import re

TYPES = {"CLAUDE", "CODEX", "COPILOT", "GEMINI", "CURSOR", "CLINE", "AIDER", "OPENCODE", "CUSTOM", "UNKNOWN"}

def normalize(agent_type: str) -> str:
    result = agent_type.upper()
    if result not in TYPES and not re.fullmatch(r"X_[A-Z0-9_]{1,32}", result):
        raise ValueError("unknown agent type")
    return result
