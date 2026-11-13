"""Installer safety tests only; these do not install or execute Basilisk."""
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from validation.basilisk import install_environment as installer


@contextmanager
def scoped_output():
    base = (ROOT / "outputs/_tests").resolve()
    base.mkdir(parents=True, exist_ok=True)
    folder = base / ("installer_" + uuid4().hex)
    folder.mkdir()
    try:
        yield folder
    finally:
        resolved = folder.resolve()
        if not resolved.is_relative_to(base) or resolved == base:
            raise RuntimeError("Refusing cleanup outside module test outputs")
        shutil.rmtree(resolved)


class InstallerSafety(unittest.TestCase):
    def test_managed_policy_is_observed_without_mutation(self):
        environment = {"CODEX_SANDBOX_NETWORK_DISABLED": "1", "PIP_NO_INDEX": "1",
                       "HTTPS_PROXY": "http://proxy.example:9", "PIP_CONFIG_FILE": "protected.ini"}
        before = environment.copy()
        policy = installer.network_policy(environment)
        self.assertTrue(policy["online_blocked"])
        self.assertFalse(policy["policy_overridden"])
        self.assertEqual(environment, before)
        self.assertNotIn("http://proxy.example:9", json.dumps(policy))
        self.assertFalse(installer.network_policy({"PIP_NO_INDEX": "false"})["online_blocked"])

    def test_environment_stays_in_scope_and_protects_existing_envs(self):
        for target in (ROOT, ROOT.parent / "escape", ROOT / ".venv", ROOT / ".venv/lib/new",
                       ROOT / ".venv-basilisk", ROOT / ".venv-basilisk/nested", ROOT / "_interface/new"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                installer.target_environment(target)
        self.assertEqual(installer.target_environment(ROOT / ".venv-basilisk-external"),
                         (ROOT / ".venv-basilisk-external").resolve())

    def test_wheelhouse_rejects_absent_and_tampered_official_wheel(self):
        with scoped_output() as folder:
            with self.assertRaisesRegex(ValueError, "lacks the official wheel"):
                installer.check_wheelhouse(folder)
            (folder / installer.WHEEL_NAME).write_bytes(b"untrusted placeholder")
            with self.assertRaisesRegex(ValueError, "SHA256"):
                installer.check_wheelhouse(folder)

    def test_existing_unowned_environment_never_runs_subprocess(self):
        with scoped_output() as folder, patch.object(installer, "ROOT", folder), patch.object(installer, "run") as subprocess:
            envdir = folder / ".venv-basilisk-external"
            envdir.mkdir()
            sentinel = envdir / "keep.txt"
            sentinel.write_text("existing environment", encoding="utf8")
            report = folder / "report.json"
            self.assertEqual(installer.main(["--environment", str(envdir), "--resume-existing", "--report", str(report)]), 2)
            subprocess.assert_not_called()
            evidence = json.loads(report.read_text(encoding="utf8"))
            self.assertEqual(evidence["status"], "blocked")
            self.assertFalse(evidence["external_dynamics_executed"])
            self.assertFalse(evidence["install_attempted"])
            self.assertEqual(sentinel.read_text(encoding="utf8"), "existing environment")

    def test_existing_reports_and_protected_report_paths_never_run_subprocess(self):
        with scoped_output() as folder, patch.object(installer, "ROOT", folder), patch.object(installer, "run") as subprocess:
            report = folder / "report.json"
            report.write_text("preserve", encoding="utf8")
            with self.assertRaises(FileExistsError):
                installer.main(["--report", str(report)])
            for name in (".venv", ".venv-basilisk", "_interface"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    installer.main(["--report", str(folder / name / "report.json")])
            self.assertEqual(report.read_text(encoding="utf8"), "preserve")
            subprocess.assert_not_called()


if __name__ == "__main__":
    unittest.main()
