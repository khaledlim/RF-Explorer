import importlib.metadata
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rf_explorer.inspect_cli import run_cli


class InspectCliTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def result(self, *arguments):
        output = self.root / "result.json"
        code = run_cli([*arguments, "--output", str(output)])
        return code, json.loads(output.read_text(encoding="utf-8"))

    def test_environment_adds_tool_versions_for_the_editor(self):
        scan = {"robot": [["BuiltIn", 3]], "python": [], "packages": []}
        with patch("rf_explorer.web.worker._environment", return_value=dict(scan)):
            code, result = self.result("environment")
        self.assertEqual(code, 0)
        self.assertTrue(result["ok"])
        self.assertNotIn("robocop_version", result["data"])
        self.assertNotIn("rf_explorer_version", result["data"])

    def test_failures_are_written_as_json_with_a_failing_exit_code(self):
        code, result = self.result("search", "--pattern", "(")
        self.assertEqual(code, 1)
        self.assertFalse(result["ok"])
        self.assertIn("unterminated", result["error"])

    def test_package_details_reuse_the_web_metadata(self):
        code, result = self.result("package", "--name", "robotframework")
        self.assertEqual(code, 0)
        data = result["data"]
        self.assertEqual(data["name"].casefold(), "robotframework")
        for key in ("version", "summary", "location", "modules", "requires", "required_by", "project_urls", "installer"):
            self.assertIn(key, data)
        (self.root / "result.json").unlink()
        code, result = self.result("package", "--name", "no-such-package-rf-explorer")
        self.assertEqual((code, result["error"]), (1, "Package not found in this environment."))

    def test_config_info_prefers_the_project_config_and_creates_the_personal_file_on_request(self):
        environment = {"APPDATA": str(self.root / "appdata"), "XDG_CONFIG_HOME": str(self.root / "xdg")}
        folder = self.project(suite="*** Test Cases ***\nExample\n    Log    hello\n")
        with patch.dict(os.environ, environment):
            code, result = self.result("config", "--path", str(folder))
            self.assertEqual((code, result["data"]["global_exists"], result["data"]["project"]), (0, False, None))
            (self.root / "result.json").unlink()
            (folder / "pyproject.toml").write_text("[tool.robocop.lint]\nselect = []\n", encoding="utf-8")
            code, result = self.result("config", "--path", str(folder))
            self.assertEqual(Path(result["data"]["project"]).name, "pyproject.toml")
            (self.root / "result.json").unlink()
            (folder / "robocop.toml").write_text("[tool.robocop]\n", encoding="utf-8")
            code, result = self.result("config", "--path", str(folder), "--create-global")
            data = result["data"]
            self.assertEqual(Path(data["project"]).name, "robocop.toml")
            self.assertTrue(data["created"] and data["global_exists"])
            self.assertTrue(Path(data["global"]).is_file())
            self.assertTrue(str(Path(data["global"])).startswith(str(self.root)))

    def test_target_environments_are_inspected_with_their_own_interpreter(self):
        import venv
        folder = self.root / "other-venv"
        venv.create(folder, with_pip=False)
        code, result = self.result("interpreter", "--path", str(folder))
        self.assertEqual((code, result["data"]["kind"], result["data"]["server"]), (0, "venv", False))
        (self.root / "result.json").unlink()
        code, result = self.result("environment", f"--target={folder}")
        self.assertEqual(code, 0, result)
        self.assertTrue(result["data"]["interpreter"].startswith(str(folder)))
        self.assertIsNone(result["data"]["robot_version"])
        (self.root / "result.json").unlink()
        code, result = self.result("search", "--pattern", "log", "--target", str(folder))
        self.assertEqual(code, 1)
        self.assertIn("Robot Framework is not installed", result["error"])
        (self.root / "result.json").unlink()
        code, result = self.result("package", "--name", "robotframework", f"--target={folder}")
        self.assertEqual((code, result["error"]), (1, "Package not found in this environment."))

    def test_an_invalid_target_is_reported_and_the_current_interpreter_needs_no_delegation(self):
        code, result = self.result("environment", f"--target={self.root / 'missing'}")
        self.assertEqual(code, 1)
        self.assertIn("Choose a virtual environment", result["error"])
        (self.root / "result.json").unlink()
        scan = {"robot": [], "python": [], "packages": []}
        with patch("rf_explorer.web.worker._environment", return_value=dict(scan)):
            code, result = self.result("environment", f"--target={sys.executable}")
        self.assertEqual((code, result["ok"]), (0, True))

    def test_interpreters_lists_what_the_web_picker_offers(self):
        found = [{"path": "python", "name": "Server", "server": True}]
        with patch("rf_explorer.web.interpreters.detect", return_value=found) as detect:
            code, result = self.result("interpreters", "--refresh")
        self.assertEqual((code, result["data"]["interpreters"]), (0, found))
        detect.assert_called_once_with(True)

    def test_library_documentation_reports_sources_and_libdoc(self):
        libdoc = self.root / "libdoc"
        code, result = self.result("library", "--name", "Collections", "--libdoc-dir", str(libdoc))
        self.assertEqual(code, 0)
        data = result["data"]
        self.assertTrue(data["source"].endswith("Collections.py"))
        keyword = next(item for item in data["entries"] if item["name"] == "Append To List")
        self.assertEqual(keyword["source"], data["source"])
        self.assertGreater(keyword["line"], 0)
        self.assertTrue((libdoc / data["libdoc_artifact"]).is_file())

    def project(self, **files):
        folder = self.root / "project"
        folder.mkdir()
        for name, text in files.items():
            (folder / f"{name}.robot").write_bytes(text.encode("utf-8"))
        return folder

    @unittest.skipUnless(importlib.util.find_spec("robocop"), "Robocop is not installed")
    def test_robocop_fix_applies_safe_fixes_and_reports_only_changed_files(self):
        folder = self.project(
            dirty="*** Test Cases ***\nExample\n    Log    hello   \n",
            clean="*** Test Cases ***\nOther\n    Log    hello\n",
        )
        code, result = self.result("robocop", "--action", "fix", "--path", str(folder))
        self.assertEqual(code, 0)
        self.assertEqual(result["data"]["changed"], ["dirty.robot"])
        self.assertNotIn("hello   ", (folder / "dirty.robot").read_text(encoding="utf-8"))

    @unittest.skipUnless(importlib.util.find_spec("robocop"), "Robocop is not installed")
    def test_robocop_format_rewrites_files_and_a_second_run_changes_nothing(self):
        folder = self.project(messy="*** Test Cases ***\nExample\n    Log     hello\n")
        code, first = self.result("robocop", "--action", "format", "--path", str(folder))
        self.assertEqual((code, first["data"]["changed"]), (0, ["messy.robot"]))
        self.assertNotIn(b"\r\n", (folder / "messy.robot").read_bytes())
        (self.root / "result.json").unlink()
        code, second = self.result("robocop", "--action", "format", "--path", str(folder))
        self.assertEqual((code, second["data"]["changed"]), (0, []))

    def test_robocop_tools_report_a_missing_project_or_installation(self):
        code, result = self.result("robocop", "--action", "fix", "--path", str(self.root / "missing"))
        self.assertEqual(code, 1)
        self.assertIn("not found", result["error"])
        (self.root / "result.json").unlink()
        folder = self.project(suite="*** Test Cases ***\nExample\n    Log    hello\n")
        with patch("rf_explorer.audit.analysis.importlib.metadata.version", side_effect=importlib.metadata.PackageNotFoundError):
            code, result = self.result("robocop", "--action", "format", "--path", str(folder))
        self.assertEqual((code, result["error"]), (1, "Robocop is not installed."))


if __name__ == "__main__":
    unittest.main()
