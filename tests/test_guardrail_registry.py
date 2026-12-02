import tempfile
from pathlib import Path
import unittest

from acp.guardrail_registry import coverage, drift, evaluate, materialize, request_exception
from acp.storage import ACPError, Storage

class GuardrailRegistryTest(unittest.TestCase):
    def test_210_manifests_coverage_and_fail_closed_evaluation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s = Storage(root / "state"); s.init()
            directory = root / ".ai/guardrails"
            self.assertEqual(210, materialize(directory, upgrade=True)["total"])
            self.assertEqual([], materialize(directory)["created"])
            matrix = coverage(directory)
            self.assertEqual(210, matrix["registered"])
            self.assertEqual(9, matrix["validator_available"])
            self.assertEqual(201, sum(x["implementation"] == "DECLARED_ONLY" for x in matrix["matrix"]))
            self.assertEqual([], drift(directory)["drift"])
            self.assertEqual("ALLOW", evaluate(s, directory, "GR-SEC-003", {"relative_path": "tasks/x.json"})["result"])
            self.assertEqual("DENY", evaluate(s, directory, "GR-SEC-003", {"relative_path": "../escape"})["result"])
            self.assertEqual("UNVERIFIABLE", evaluate(s, directory, "GR-TSK-001", {})["result"])
            self.assertEqual("ALLOW", evaluate(s, directory, "GR-SEC-012", {})["result"])
            s.root.chmod(0o777)
            self.assertEqual("DENY", evaluate(s, directory, "GR-SEC-012", {})["result"])

    def test_invalid_manifest_and_core_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); s = Storage(root / "state"); s.init()
            directory = root / ".ai/guardrails"; materialize(directory)
            with self.assertRaises(ACPError):
                request_exception(s, directory, "GR-SEC-001", "nonexistent", "WRITE", "x", "because")
            path = directory / "GR-SEC-003.yaml"
            path.write_text(path.read_text().replace('"Path traversal denegado"', '"changed"'))
            self.assertEqual(1, drift(directory)["count"])

    def test_upgrade_only_replaces_previous_generated_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / ".ai/guardrails"
            materialize(directory)
            previous = directory / "GR-CAS-001.yaml"
            old = previous.read_text()
            previous.write_text(old.replace('validator: "CASE_MEMBERSHIP"', 'validator: null')
                                .replace('required_enforcement_mode: "ENFORCE"',
                                         'required_enforcement_mode: "COOPERATIVE"')
                                .replace('effective_enforcement_mode: "ENFORCE"',
                                         'effective_enforcement_mode: "COOPERATIVE"')
                                .replace('implementation_status: "IMPLEMENTED_IN_ENGINE"',
                                         'implementation_status: "DECLARED_ONLY"'))
            customized = directory / "GR-CAS-002.yaml"
            customized.write_text(customized.read_text().replace('"Roles efectivos por caso"',
                                                                '"Política local de roles"'))
            result = materialize(directory, upgrade=True)
            self.assertIn("GR-CAS-001", result["upgraded"])
            self.assertNotIn("GR-CAS-002", result["upgraded"])
            self.assertIn("Política local de roles", customized.read_text())

if __name__ == "__main__": unittest.main()
