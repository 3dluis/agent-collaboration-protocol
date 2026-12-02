"""Count distinct OS principals, never agent sessions as human eyes."""
from acp.storage import ACPError

EYES = {"TWO_EYES": 1, "FOUR_EYES": 2, "SIX_EYES": 3, "EIGHT_EYES": 4}

def required(policy: dict) -> int:
    kind = policy.get("kind", "FOUR_EYES")
    if kind == "N_OF_M": return int(policy["n"])
    if kind == "ALL_APPROVERS": return len(policy["approvers"])
    if kind in EYES: return EYES[kind]
    raise ACPError("unsupported quorum policy")

def evaluate(policy: dict, votes: list[dict], author_principal: str) -> dict:
    approved = {}
    rejected = []
    for vote in votes:
        principal = vote["principal"]
        if principal == author_principal: continue
        if vote["verdict"] == "REJECTED": rejected.append(principal)
        if vote["verdict"] == "APPROVED": approved[principal] = vote
    need = required(policy)
    humans = sum(v.get("human_verified", False) for v in approved.values())
    human_need = int(policy.get("human_required", 0))
    return {"satisfied": not rejected and len(approved) >= need and humans >= human_need,
            "distinct_approvers": len(approved), "required": need, "verified_humans": humans,
            "required_humans": human_need, "rejections": sorted(set(rejected))}
