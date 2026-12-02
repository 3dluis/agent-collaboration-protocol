import os

def resolve() -> dict:
    if os.name == "nt":
        from .windows_identity import resolve as implementation
    else:
        from .unix_identity import resolve as implementation
    return implementation()
