import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rf_explorer import scanner
from rf_explorer.web import interpreters, worker


class InterpreterDiscoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def make_environment(self, name, marker="pyvenv.cfg"):
        folder = self.root / name
        executable = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        executable.parent.mkdir(parents=True)
        executable.write_bytes(b"")
        if marker == "conda-meta":
            (folder / "conda-meta").mkdir()
        else:
            (folder / marker).write_text("home = x", encoding="utf-8")
        return folder, executable.resolve()

    def test_resolve_accepts_environment_folders_and_python_only(self):
        folder, executable = self.make_environment("project-venv")
        self.assertEqual(interpreters.resolve_interpreter(folder), executable)
        self.assertEqual(interpreters.resolve_interpreter(executable), executable)
        tool = self.root / "tool.exe"
        tool.write_bytes(b"")
        for target in (tool, self.root / "missing", self.root):
            with self.assertRaises(ValueError):
                interpreters.resolve_interpreter(target)

    def test_names_and_kinds_come_from_the_environment_layout(self):
        _, venv = self.make_environment("project-venv")
        _, conda = self.make_environment("envs/robot75", "conda-meta")
        self.assertEqual((interpreters._kind(venv, "custom"), interpreters._name(venv, "venv")), ("venv", "project-venv"))
        self.assertEqual((interpreters._kind(conda, "custom"), interpreters._name(conda, "conda")), ("conda", "robot75"))

    def test_detect_deduplicates_and_keeps_server_first(self):
        venv_folder, venv = self.make_environment("project-venv")
        conda_folder, _ = self.make_environment("envs/robot75", "conda-meta")

        def describe(python, kind):
            if Path(python).name == "broken":
                return None
            return {"path": str(python), "name": Path(python).parent.parent.name, "kind": kind,
                    "server": interpreters.is_server(python), "python_version": "3.x", "robot_version": None}

        sources = {"_conda_candidates": [(conda_folder, "conda")], "_pyenv_candidates": [],
                   "_venv_home_candidates": [(venv_folder, "venv"), (venv, "venv")],
                   "_local_venv_candidates": [],
                   "_launcher_candidates": [], "_path_candidates": [(Path(sys.executable), "global")]}
        patches = [patch.object(interpreters, name, return_value=value) for name, value in sources.items()]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        with patch.object(interpreters, "_describe", side_effect=describe), patch.object(interpreters, "_cache", None):
            found = interpreters.detect(refresh=True)
        self.assertTrue(found[0]["server"])
        self.assertEqual(len(found), 3)
        self.assertEqual(sum(item["path"] == str(venv) for item in found), 1)

    def test_conda_environments_file_is_read(self):
        folder, _ = self.make_environment("custom-env", "conda-meta")
        (self.root / ".conda").mkdir()
        (self.root / ".conda" / "environments.txt").write_text(f"{folder}\n\n", encoding="utf-8")
        with patch.object(interpreters.Path, "home", return_value=self.root), patch.dict(os.environ, {"CONDA_EXE": ""}):
            self.assertIn((folder, "conda"), interpreters._conda_candidates())

    def test_local_scan_finds_nested_virtualenvs(self):
        folder, _ = self.make_environment("ZRBF/stacks/project/.venv")
        self.assertIn((folder, "venv"), interpreters._local_venv_candidates(self.root))

    def test_local_scan_includes_configured_search_folders(self):
        first, _ = self.make_environment("extra one/project/.venv")
        second, _ = self.make_environment("extra two/project/.venv")
        with patch.dict(os.environ, {"RF_EXPLORER_INTERPRETER_ROOTS": os.pathsep.join(map(str, (first.parent.parent, second.parent.parent)))}):
            found = interpreters._local_venv_candidates()
        self.assertIn((first, "venv"), found)
        self.assertIn((second, "venv"), found)

    def test_configured_root_checks_direct_venvs_before_slow_subtree(self):
        first, _ = self.make_environment("configured/venv-one")
        second, _ = self.make_environment("configured/venv-two")
        slow = first.parent / "zrbf"
        slow.mkdir()
        scandir = os.scandir
        elapsed = 0.0

        def scan_directory(folder):
            nonlocal elapsed
            if folder == slow:
                elapsed = 2.0
            return scandir(folder)

        with patch.dict(os.environ, {"RF_EXPLORER_INTERPRETER_ROOTS": str(first.parent)}), \
                patch.object(interpreters.os, "scandir", side_effect=scan_directory), \
                patch.object(interpreters.time, "monotonic", side_effect=lambda: elapsed):
            found = interpreters._local_venv_candidates()

        self.assertIn((first, "venv"), found)
        self.assertIn((second, "venv"), found)

    def test_linked_virtualenvs_keep_their_own_interpreters(self):
        environments = [self.make_environment(name) for name in ("env-one", "env-two")]
        linked_paths = {str(path) for _, path in environments}
        realpath = os.path.realpath

        def resolve_link(path, *args, **kwargs):
            return realpath(sys.executable if str(path) in linked_paths else path, *args, **kwargs)

        with patch.object(os.path, "realpath", side_effect=resolve_link), \
             patch.object(interpreters, "_cache", None), \
             patch.object(interpreters, "_conda_candidates", return_value=[]), \
             patch.object(interpreters, "_pyenv_candidates", return_value=[]), \
             patch.object(interpreters, "_venv_home_candidates", return_value=[]), \
             patch.object(interpreters, "_local_venv_candidates", return_value=[(folder, "venv") for folder, _ in environments]), \
             patch.object(interpreters, "_launcher_candidates", return_value=[]), \
             patch.object(interpreters, "_path_candidates", return_value=[]), \
             patch.object(interpreters.subprocess, "run") as probe:
            probe.return_value.stdout = '{"python_version": "3.12.0"}'
            for folder, executable in environments:
                self.assertEqual(str(interpreters.resolve_interpreter(folder)), str(executable))
                self.assertFalse(interpreters.is_server(executable))
            found = interpreters.detect(refresh=True)
        self.assertTrue(found[0]["server"])
        self.assertEqual({item["path"] for item in found[1:]}, linked_paths)
        self.assertTrue(all(item["kind"] == "venv" for item in found[1:]))
        self.assertTrue(linked_paths.issubset({call.args[0][0] for call in probe.call_args_list}))

    def test_macos_finds_homebrew_outside_path(self):
        executable = Path("/opt/homebrew/bin/python3")
        with patch.object(sys, "platform", "darwin"), patch.dict(os.environ, {"PATH": ""}), \
             patch.object(Path, "is_file", lambda path: path == executable):
            self.assertIn((executable, "global"), interpreters._path_candidates())

    def test_describe_runs_the_selected_interpreter(self):
        details = interpreters.describe(sys.executable)
        self.assertTrue(details["server"])
        self.assertEqual(details["python_version"], sys.version.split()[0])


class TargetWorkerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for module, name in ((scanner, "MODULE_PATHS"), (worker, "TARGET_PATHS")):
            patcher = patch.object(module, name, getattr(module, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        path = patch.object(sys, "path", list(sys.path))
        path.start()
        self.addCleanup(path.stop)

    def test_target_mode_hides_server_packages_and_appends_support_paths(self):
        target = self.root / "site-packages"
        target.mkdir()
        (target / "target_only_module.py").write_text("", encoding="utf-8")
        (target / "robotframework-9.9.dist-info").mkdir()
        (target / "robotframework-9.9.dist-info" / "METADATA").write_text("Name: robotframework\nVersion: 9.9\n", encoding="utf-8")
        support = self.root / "support"
        support.mkdir()
        sys.path[:] = [str(target)]
        worker.use_target_environment(self.root / "job", str(support))
        self.assertEqual(sys.path, [str(target), str(support)])
        self.assertEqual(worker.TARGET_PATHS, [str(target)])
        self.assertEqual(scanner._discover_modules(), ["target_only_module"])
        self.assertEqual(worker._target_robot_version(), "9.9")
        with patch("rf_explorer.scanner.scan_modules", return_value={"robot": [], "python": []}), \
                patch.object(worker, "_operating_system", return_value="Ubuntu 24.04.4 LTS"), \
                patch.object(worker.socket, "gethostname", return_value="scan-host"), \
                patch.object(worker.platform, "machine", return_value="x86_64"):
            data = worker._environment()
        self.assertEqual([package["name"] for package in data["packages"]], ["robotframework"])
        self.assertEqual(data["robot_version"], "9.9")
        self.assertEqual(data["operating_system"], "Ubuntu 24.04.4 LTS")
        self.assertEqual(data["architecture"], "x86_64")
        self.assertEqual(data["hostname"], "scan-host")

    def test_os_label_includes_linux_distribution(self):
        with patch.object(worker.platform, "system", return_value="Linux"), \
                patch.object(Path, "read_text", return_value='PRETTY_NAME="Red Hat Enterprise Linux 8.10"\n'):
            self.assertEqual(worker._operating_system(), "Red Hat Enterprise Linux 8.10")

    def test_robot_tasks_require_robot_in_the_target(self):
        worker.TARGET_PATHS = [str(self.root)]
        with self.assertRaisesRegex(ValueError, "Robot Framework is not installed"):
            worker._require_target_robot()


if __name__ == "__main__":
    unittest.main()
