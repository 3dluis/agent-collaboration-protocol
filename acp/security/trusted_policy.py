"""Conservative Unix administrator policy check for cross-user authority."""
import os
from pathlib import Path
import stat

def administrator_owned(path: Path) -> bool:
    if os.name == "nt" or not path.is_absolute(): return False
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except OSError:
            return False
        if stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            return False
    return path.is_file()
