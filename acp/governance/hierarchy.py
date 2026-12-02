from acp.storage import ACPError

def validate(parents: dict[str, str | None]) -> None:
    for node in parents:
        seen = set(); current = node
        while current is not None:
            if current in seen: raise ACPError("authority hierarchy cycle")
            seen.add(current)
            current = parents.get(current)
