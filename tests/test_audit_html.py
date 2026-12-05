import os
import tempfile
import unittest
from pathlib import Path

from rf_explorer.audit.exporters.html import _repository_data, _suite_metadata
from rf_explorer.audit.exporters.i18n import TRANSLATIONS


class DataDriverFileLinkTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.path = self.root / "JDD_rbus.xlsx"
        self.path.touch()

    def metadata(self, path):
        suite = {
            "suite_types": ["ddt"],
            "data_driver_file": "JDD_RBUS.xlsx",
            "data_driver_path": str(path),
            "data_driver_file_found": True,
            "data_driver_rows": 13,
        }
        return _suite_metadata(suite, TRANSLATIONS["en"], str(self.root))

    def test_existing_excel_link_uses_repository_filename(self):
        html = self.metadata(self.path)
        self.assertIn("data-goto-path='JDD_rbus.xlsx'", html)
        self.assertIn(">JDD_RBUS.xlsx</button>", html)

    @unittest.skipUnless(os.name == "nt", "Windows case-insensitive file resolution")
    def test_differently_cased_datadriver_reference_uses_real_filename(self):
        reference = self.root / "JDD_RBUS.xlsx"
        self.assertTrue(reference.is_file())
        html = self.metadata(reference)
        self.assertIn("data-goto-path='JDD_rbus.xlsx'", html)
        self.assertNotIn("data-goto-path='JDD_RBUS.xlsx'", html)
        self.assertIn(">JDD_RBUS.xlsx</button>", html)


class OfficeRepositoryPreviewTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def repository_data(self):
        result = type("Result", (), {"files": []})()
        return _repository_data(str(self.root), str(self.root / "report.html"), result, {}, {})

    def test_docx_text_is_embedded_for_preview(self):
        from docx import Document
        path = self.root / "guide.docx"
        document = Document()
        document.add_paragraph("User guide text")
        document.save(path)

        entry = next(item for item in self.repository_data()["files"] if item["path"] == "guide.docx")
        self.assertTrue(entry["office"])
        self.assertIn("User guide text", entry["content"])

    def test_pptx_slide_text_is_embedded_for_preview(self):
        from pptx import Presentation
        from pptx.util import Inches
        path = self.root / "slides.pptx"
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        shape = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
        shape.text = "Quarterly results"
        presentation.save(path)

        entry = next(item for item in self.repository_data()["files"] if item["path"] == "slides.pptx")
        self.assertTrue(entry["office"])
        self.assertIn("Quarterly results", entry["content"])

if __name__ == "__main__":
    unittest.main()