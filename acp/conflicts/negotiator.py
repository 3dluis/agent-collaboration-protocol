"""Finite negotiation: every party must accept one exact proposal."""
from acp.core import Messenger, own_agent, event
from acp.storage import ACPError, Storage, safe_id, timestamp, utc

STRATEGIES = {"WAIT", "SPLIT_RESOURCE", "TRANSFER_LOCK", "RESCHEDULE", "JOINT_IMPLEMENTATION",
              "DELEGATE", "MERGE_PROPOSAL", "ESCALATE"}

class Negotiator:
    def __init__(self, s: Storage): self.s = s

    def propose(self, conflict_id: str, actor: str, strategy: str, details: str) -> dict:
        own_agent(self.s, actor)
        if strategy not in STRATEGIES: raise ACPError("invalid negotiation strategy")
        def change(c):
            if actor not in c["parties"]: raise ACPError("not a conflict party", 5)
            if c["state"] != "OPEN": raise ACPError("conflict closed", 3)
            if len(c.get("proposals", [])) >= 6: raise ACPError("negotiation rounds exhausted; escalate", 3)
            c.setdefault("proposals", []).append({"actor": actor, "strategy": strategy,
                                                    "details": details, "at": utc(), "acceptances": [actor]})
            return c
        result = self.s.mutate(f"conflicts/{safe_id(conflict_id)}.json", change)
        others = [x for x in result["parties"] if x != actor]
        if others: Messenger(self.s).send(actor, others, "CONFLICT_PROPOSAL",
                                        {"conflict_id": conflict_id, "strategy": strategy, "details": details})
        return result

    def accept(self, conflict_id: str, actor: str, proposal_index: int) -> dict:
        own_agent(self.s, actor)
        def change(c):
            if actor not in c["parties"]: raise ACPError("not a conflict party", 5)
            if c["state"] != "OPEN": raise ACPError("conflict closed", 3)
            try: proposal = c["proposals"][proposal_index]
            except IndexError: raise ACPError("proposal missing", 3)
            proposal["acceptances"] = sorted(set(proposal["acceptances"] + [actor]))
            if set(proposal["acceptances"]) == set(c["parties"]):
                c["state"] = "RESOLVED"; c["resolution"] = proposal
            return c
        result = self.s.mutate(f"conflicts/{safe_id(conflict_id)}.json", change)
        if result["state"] == "RESOLVED": event(self.s, "CONFLICT_RESOLVED", conflict_id=conflict_id)
        return result
