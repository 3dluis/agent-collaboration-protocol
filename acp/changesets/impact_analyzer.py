from acp.locking.hierarchy import overlaps

def compare(candidate: dict, active: list[dict]) -> list[dict]:
    found = []
    for other in active:
        if other["changeset_id"] == candidate["changeset_id"] or other["state"] in ("CANCELLED", "INTEGRATED"):
            continue
        resources = [(a, b) for a in candidate["resources"] for b in other["resources"] if overlaps(a, b)]
        if resources:
            found.append({"other_changeset": other["changeset_id"], "other_session": other["session_id"],
                          "overlaps": resources, "potential_conflict": True})
    return found
