import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import io

ROOT = Path(__file__).resolve().parents[1]

class CLITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"; self.repo.mkdir()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.env = dict(os.environ, ACP_HOME=str(Path(self.tmp.name) / "state"), PYTHONPATH=str(ROOT))

    def tearDown(self): self.tmp.cleanup()

    def run_cli(self, *args, expected=0):
        p = subprocess.run([sys.executable, "-m", "acp", *args], cwd=self.repo, env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, expected, p.stderr)
        return json.loads(p.stdout if expected == 0 else p.stderr)

    def test_session_route_and_checkpoint(self):
        self.run_cli("init")
        first = self.run_cli("session", "create", "--agent-type", "CODEX", "--project", "P")["data"]
        second = self.run_cli("session", "create", "--agent-type", "CLAUDE", "--project", "P")["data"]
        msg = self.run_cli("message", "send", "--sender", first["agent_id"],
                           "--to-session", second["session_id"], "--type", "QUERY",
                           "--payload", '{"text":"hello"}')["data"]
        self.assertEqual(msg["recipients"], [second["agent_id"]])
        self.assertEqual(len(self.run_cli("message", "inbox", second["agent_id"])["data"]), 1)
        self.run_cli("message", "ack", second["agent_id"], msg["message_id"], "--processed")
        self.assertEqual(self.run_cli("message", "inbox", second["agent_id"])["data"], [])
        self.run_cli("session", "checkpoint", first["session_id"], "--data", '{"step":2}')
        self.assertEqual(self.run_cli("session", "inspect", first["session_id"])["data"]["checkpoint"], {"step": 2})

    def test_invalid_home_and_spoof(self):
        self.env["ACP_HOME"] = "relative"
        self.run_cli("doctor", expected=2)
        self.env["ACP_HOME"] = str(Path(self.tmp.name) / "state")
        self.run_cli("init")
        self.run_cli("session", "create", "--agent-type", "CODEX", "--role", "admin", expected=5)
        self.assertEqual(self.run_cli("governance", "status")["data"]["mode"], "DISABLED")
        self.assertFalse(self.run_cli("artifact", "openspec", "--root", str(ROOT))["data"]["detected"])

    def test_bootstrap_dry_run_and_idempotent_existing_config(self):
        dry = self.run_cli("init", "--dry-run", "--profile", "collaborative")["data"]
        self.assertTrue(dry["dry_run"])
        self.assertFalse((self.repo / ".ai").exists())
        first = self.run_cli("init", "--profile", "collaborative")["data"]
        self.assertTrue((self.repo / ".ai/guardrails").is_dir())
        catalog = json.loads((self.repo / ".ai/guardrails/catalog.json").read_text())
        self.assertEqual(len(catalog["guardrails"]), 210)
        self.assertEqual(len(self.run_cli("guardrail", "list")["data"]), 210)
        config = self.repo / "config/acp/project.json"
        before = config.read_bytes()
        second = self.run_cli("init", "--profile", "collaborative", "--repair")["data"]
        self.assertEqual(config.read_bytes(), before)
        self.assertFalse(second["created"])
        self.assertEqual(first["target_branch"], second["target_branch"])
        self.run_cli("init", "--profile", "collaborative", "--target-branch", "other", expected=5)

    def test_bootstrap_yaml_config_and_home_override(self):
        schema = json.loads((ROOT / "schemas/acp-project-bootstrap-v1.schema.json").read_text())
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual("acp.project/v1", schema["properties"]["apiVersion"]["const"])
        config = Path(self.tmp.name) / "project.yaml"
        home = Path(self.tmp.name) / "configured-state"
        branch = subprocess.run(["git", "branch", "--show-current"], cwd=self.repo,
                                capture_output=True, text=True, check=True).stdout.strip()
        config.write_text(f"apiVersion: acp.project/v1\nkind: ACPProject\nprofile: collaborative\n"
                          f"project: example\ntarget_branch: {branch}\nacp_home: {home}\n")
        self.env.pop("ACP_HOME")
        result = self.run_cli("init", "--config", str(config))["data"]
        self.assertEqual("collaborative", result["profile"])
        self.assertEqual("example", result["project"])
        self.assertTrue(home.is_dir())
        self.assertEqual([], self.run_cli("init", "--config", str(config))["data"]["created"])
        bad = Path(self.tmp.name) / "bad.yaml"
        bad.write_text("apiVersion: acp.project/v1\nprofile: !!python/object/apply:os.system ['true']\n")
        self.run_cli("init", "--config", str(bad), expected=2)
        bad.write_text("profile: standalone\nprofile: strict\n")
        self.run_cli("init", "--config", str(bad), expected=2)

    def test_interactive_init_collects_validated_values(self):
        from acp.cli import _interactive_init, parser
        class Terminal(io.StringIO):
            def isatty(self): return True
        args = parser().parse_args(["init", "--interactive", "--dry-run"])
        self.env.pop("ACP_HOME", None)
        with patch.dict(os.environ, {"ACP_HOME": ""}), \
             patch("acp.bootstrap.discover", return_value={"repo": str(self.repo), "branch": "main"}), \
             patch("acp.cli.root_path", return_value=Path(self.tmp.name) / "default-home"):
            root = _interactive_init(args, {}, input_stream=Terminal("collaborative\nP\ndevelop\n" +
                                                                  str(Path(self.tmp.name) / "chosen-home") + "\n"),
                                     prompt_stream=io.StringIO())
        self.assertEqual("collaborative", args.profile)
        self.assertEqual("develop", args.target_branch)
        self.assertEqual(Path(self.tmp.name) / "chosen-home", root)
        self.assertFalse(args.interactive)
        self.run_cli("init", "--interactive", expected=5)

    def test_session_start_context_and_end(self):
        self.run_cli("init")
        started = self.run_cli("session", "start", "--agent-type", "CODEX")["data"]
        sid = started["session_id"]
        self.assertEqual(self.run_cli("session", "context", sid, "--resume")["data"]["session_id"], sid)
        self.assertEqual(self.run_cli("session", "start", "--agent-type", "CODEX", "--resume", sid)["data"]["session_id"], sid)
        ended = self.run_cli("session", "end", sid)["data"]
        self.assertEqual(ended["state"], "TERMINATED")
        self.run_cli("session", "start", "--agent-type", "CODEX", "--resume", sid, expected=5)

    def test_claude_hook_lifecycle_simulated(self):
        script = ROOT / "bin" / "acp-claude-hook.py"
        def hook(event, source="startup"):
            p = subprocess.run([sys.executable, str(script)], cwd=self.repo, env=self.env,
                               input=json.dumps({"session_id": "native-test-001", "hook_event_name": event, "source": source}),
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout
        first = hook("SessionStart")
        self.assertEqual(hook("SessionStart", "compact"), first)
        hook("SessionEnd")
        self.assertEqual(hook("SessionStart", "resume"), first)

if __name__ == "__main__": unittest.main()
