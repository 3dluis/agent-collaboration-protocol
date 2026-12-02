import os
import pwd

def resolve() -> dict:
    uid = os.geteuid()
    p = pwd.getpwuid(uid)
    return {"name": p.pw_name, "uid": str(uid), "sid": None,
            "domain": None, "origin": "nss-unverified", "effective": True}
