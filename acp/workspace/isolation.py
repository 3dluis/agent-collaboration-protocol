"""Decide whether worktree sharing is permitted by process identity."""
from acp.storage import ACPError

def choose(session: dict, all_sessions: list[dict], strategy: str = "auto") -> str:
    if strategy not in ("auto", "worktree", "clone"):
        raise ACPError("unknown isolation strategy")
    principals = {x.get("principal") for x in all_sessions if x.get("status") != "TERMINATED"}
    if strategy == "worktree" and principals - {session["principal"]}:
        raise ACPError("shared Git metadata across OS principals requires independent clones", 4)
    return "clone" if strategy == "clone" or (strategy == "auto" and principals - {session["principal"]}) else "worktree"
