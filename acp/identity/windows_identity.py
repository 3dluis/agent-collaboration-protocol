import getpass
import os
import subprocess

def resolve() -> dict:
    # whoami /user returns the token SID; environment names are descriptive only.
    proc = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError("cannot verify Windows token SID")
    import csv
    row = next(csv.reader(proc.stdout.splitlines()))
    if len(row) < 2 or not row[1].startswith("S-"):
        raise RuntimeError("invalid Windows token SID")
    qualified, sid = row[0], row[1]
    domain, _, name = qualified.rpartition("\\")
    return {"name": name or getpass.getuser(), "uid": None, "sid": sid,
            "domain": domain or None, "origin": "windows-token", "effective": True}
