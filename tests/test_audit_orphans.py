import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from rf_explorer.audit.exporters.html import _repository_data, _robot_dependencies


class OrphanResourceAuditTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / "suite.robot").write_text(
            "*** Settings ***\nResource    used.resource\n"
            "*** Test Cases ***\nExample\n    Shared Action\n",
            encoding="utf-8",
        )
        (self.root / "used.resource").write_text(
            "*** Keywords ***\nShared Action\n    No Operation\n",
            encoding="utf-8",
        )
        (self.root / "orphan.resource").write_text(
            "*** Keywords ***\nUnused Action\n    No Operation\n",
            encoding="utf-8",
        )
        self.result = SimpleNamespace(files=[{
            "type": "suite",
            "file": str(self.root / "suite.robot"),
            "test_count": 1,
            "tests": ["Example"],
        }])

    def test_orphan_status_reaches_file_tree_not_resource_graph(self):
        data = _repository_data(str(self.root), str(self.root / "report.html"), self.result, {}, {})
        orphan = next(item for item in data["files"] if item["path"] == "orphan.resource")
        used = next(item for item in data["files"] if item["path"] == "used.resource")
        self.assertTrue(orphan["orphan"])
        self.assertNotIn("orphan", orphan["graph"])
        self.assertNotIn("orphan", used)
        self.assertEqual(data["architecture"]["summary"]["orphan"], 1)

    def test_robot_file_without_recognized_tests_is_never_an_orphan_resource(self):
        (self.root / "other-language.robot").write_text(
            "*** Settings ***\nLanguage: French\n*** Keywords ***\nShared Action\n    No Operation\n",
            encoding="utf-8",
        )
        data = _repository_data(str(self.root), str(self.root / "report.html"), self.result, {}, {})
        robot_file = next(item for item in data["architecture"]["nodes"] if item["id"] == "f:other-language.robot")
        self.assertEqual(robot_file["kind"], "suite")
        self.assertNotIn("flags", robot_file)
        self.assertNotIn("orphan", next(item for item in data["files"] if item["path"] == "other-language.robot"))
        self.assertEqual(data["architecture"]["summary"]["orphan"], 1)

    def test_duplicate_keyword_definitions_are_attached_to_each_file(self):
        duplicate = self.root / "duplicate.resource"
        duplicate.write_text("*** Keywords ***\nShared Action\n    No Operation\n", encoding="utf-8")
        result = SimpleNamespace(files=[
            *self.result.files,
            {"type": "keywords", "keyword_type": "user", "file": str(self.root / "used.resource"), "values": ["Shared Action"]},
            {"type": "keywords", "keyword_type": "user", "file": str(duplicate), "values": ["Shared Action"]},
        ])

        data = _repository_data(str(self.root), str(self.root / "report.html"), result, {}, {})
        used = next(item for item in data["files"] if item["path"] == "used.resource")
        duplicate_file = next(item for item in data["files"] if item["path"] == "duplicate.resource")
        self.assertEqual(used["duplicate_keywords"][0]["name"], "Shared Action")
        self.assertEqual(used["duplicate_keywords"][0]["files"], ["duplicate.resource"])
        self.assertEqual(duplicate_file["duplicate_keywords"][0]["files"], ["used.resource"])

    def test_installed_package_resource_is_not_an_unresolved_path(self):
        external_resource = self.root / "site-packages" / "MGEN-Keywords" / "IHM.resource"
        external_resource.parent.mkdir(parents=True)
        external_resource.write_text("*** Keywords ***\nOpen Page\n    No Operation\n", encoding="utf-8")
        distribution = SimpleNamespace(
            files=[Path("MGEN-Keywords/IHM.resource")],
            metadata={"Name": "MGEN-Keywords"},
            locate_file=lambda _: external_resource,
        )
        content = "*** Settings ***\nResource    MGEN-Keywords/IHM.resource\n"
        with patch("rf_explorer.audit.exporters.html.importlib.metadata.distribution", return_value=distribution):
            imports, _ = _robot_dependencies(content, str(self.root / "suite.robot"), str(self.root))

        self.assertEqual(imports, [{"kind": "library", "name": "MGEN-Keywords/IHM.resource", "path": None}])


if __name__ == "__main__":
    unittest.main()