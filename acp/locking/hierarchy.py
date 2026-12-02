"""Parent and child conflict relationships."""

def overlaps(a: str, b: str) -> bool:
    if a == b or a.startswith("project:") or b.startswith("project:"):
        return True
    ka, va = a.split(":", 1); kb, vb = b.split(":", 1)
    if ka == "dir" and kb in ("dir", "file", "symbol", "module", "config", "migration"):
        return vb == va or vb.startswith(va.rstrip("/") + "/")
    if kb == "dir": return overlaps(b, a)
    if ka == "file" and kb == "symbol": return vb.split("#", 1)[0] == va
    if kb == "file" and ka == "symbol": return va.split("#", 1)[0] == vb
    if ka == "symbol" and kb == "symbol": return va == vb
    if ka == kb and ka in ("endpoint", "database", "contract", "module"):
        return va == vb or va.startswith(vb.rstrip("/") + "/") or vb.startswith(va.rstrip("/") + "/")
    return False


def covers(scope: str, resource: str) -> bool:
    """Whether a declared scope includes a concrete resource (not symmetric)."""
    if scope == resource or scope.startswith("project:"): return True
    kind, value = scope.split(":", 1)
    other_kind, other = resource.split(":", 1)
    if kind == "dir" and other_kind in {"dir", "file", "symbol", "module", "config", "migration"}:
        return other == value or other.startswith(value.rstrip("/") + "/")
    if kind == "file" and other_kind == "symbol":
        return other.split("#", 1)[0] == value
    if kind in {"module", "database", "endpoint", "contract"} and kind == other_kind:
        return other.startswith(value.rstrip("/") + "/")
    return False
