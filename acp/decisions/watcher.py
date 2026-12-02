"""Deterministic timeout handling; silence never means approval."""
from datetime import datetime, timezone

from acp.core import event
from acp.storage import ACPError, Storage, utc

POLICIES = {"WAIT_INDEFINITELY", "WAIT_WITH_TIMEOUT", "ESCALATE_TO_PARENT", "DELEGATE_TO_BACKUP",
            "USE_AUTHORIZED_AGENT", "CONTINUE_INDEPENDENT_TASKS", "REQUIRE_HUMAN", "DENY_ON_TIMEOUT",
            "APPLY_PREAPPROVED_POLICY"}

def tick(s: Storage) -> list[dict]:
    changed = []
    now = datetime.now(timezone.utc)
    for request in s.list("decisions/requests"):
        if request["state"] != "PENDING" or not request.get("deadline"): continue
        try: deadline = datetime.fromisoformat(request["deadline"].replace("Z", "+00:00"))
        except ValueError: continue
        if deadline > now: continue
        policy = request["absence_policy"]
        if policy in ("WAIT_INDEFINITELY", "REQUIRE_HUMAN", "CONTINUE_INDEPENDENT_TASKS"):
            continue
        target = "EXPIRED" if policy in ("WAIT_WITH_TIMEOUT", "DENY_ON_TIMEOUT") else "ESCALATED"
        def change(old):
            if old["state"] != "PENDING": return old
            old["state"] = target; old["timeout_at"] = utc()
            return old
        result = s.mutate(f"decisions/requests/{request['decision_id']}.json", change)
        changed.append(result)
        event(s, "DECISION_TIMEOUT", decision_id=request["decision_id"], state=target)
    return changed
