def principal(os_identity: dict) -> str:
    """Stable principal. SID/UID outranks display name and environment."""
    return os_identity.get("sid") or ("uid:" + str(os_identity["uid"]))
