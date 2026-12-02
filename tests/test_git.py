from pathlib import Path
import subprocess
import tempfile
import unittest

from acp.core import GitCoordinator
from acp.storage import Storage

class GitConflictTest(unittest.TestCase):
    def test_detects_real_merge_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"; repo.mkdir()
            def git(*args):
                return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
            git("init", "-q")
            git("config", "user.email", "acp-test@example.invalid")
            git("config", "user.name", "ACP Test")
            file = repo / "x.txt"; file.write_text("base\n")
            git("add", "x.txt"); git("commit", "-qm", "base")
            base = git("branch", "--show-current")
            git("checkout", "-qb", "feature")
            file.write_text("feature\n"); git("commit", "-qam", "feature")
            git("checkout", "-q", base)
            file.write_text("main\n"); git("commit", "-qam", "main")
            merge = subprocess.run(["git", "merge", "feature"], cwd=repo, capture_output=True, text=True)
            self.assertNotEqual(merge.returncode, 0)
            import os
            old = os.getcwd()
            try:
                os.chdir(repo)
                self.assertEqual(GitCoordinator(Storage(repo / ".acp")).conflicts(), ["x.txt"])
            finally:
                os.chdir(old)

if __name__ == "__main__": unittest.main()
