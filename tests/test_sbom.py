import copy
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import venv
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import load_workbook

from rf_explorer.sbom.cli import ASCII_LOGO, main
from rf_explorer.sbom.core import (
    ReportError, advisory_severity, audit_bom, collect, environment_name, generate, resolve_python, select_library,
)
from rf_explorer.sbom.reports import write_reports


def fixture():
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
        "components": [
            {"bom-ref": "app", "name": "my-app", "version": "1", "type": "library"},
            {"bom-ref": "dep", "name": "dep", "version": "2", "type": "library"},
            {"bom-ref": "pip", "name": "pip", "version": "3", "type": "library"},
        ],
        "dependencies": [
            {"ref": "app", "dependsOn": ["dep"]},
            {"ref": "dep", "dependsOn": ["app"]}, {"ref": "pip", "dependsOn": []},
        ],
    }


class SbomReporterTests(unittest.TestCase):
    def test_library_transitive_cycle_and_name_normalization(self):
        bom = fixture()
        result = select_library(bom, "My_App")
        self.assertEqual({c["name"] for c in result["components"]}, {"my-app", "dep"})
        self.assertEqual(result["metadata"]["component"]["name"], "my-app")
        self.assertNotIn("metadata", bom)

    def test_library_can_be_named_by_what_it_imports(self):
        bom = fixture()
        with patch("rf_explorer.sbom.core.library_providers", return_value=["My-App"]) as providers:
            result = select_library(bom, "MyAppLibrary", Path(sys.executable))
        providers.assert_called_once()
        self.assertEqual(result["metadata"]["component"]["name"], "my-app")
        with patch("rf_explorer.sbom.core.library_providers", return_value=["my-app", "dep"]):
            with self.assertRaisesRegex(ReportError, "several distributions"):
                select_library(fixture(), "Shared", Path(sys.executable))
        with patch("rf_explorer.sbom.core.library_providers", return_value=[]):
            with self.assertRaisesRegex(ReportError, "Use the package name"):
                select_library(fixture(), "Nothing", Path(sys.executable))
        standard = fixture()
        standard["components"].append({"bom-ref": "rf", "name": "robotframework", "version": "7", "type": "library"})
        standard["dependencies"].append({"ref": "rf", "dependsOn": []})
        with patch("rf_explorer.sbom.core.library_providers", return_value=[]):
            self.assertEqual(select_library(standard, "DateTime", Path(sys.executable))["metadata"]["component"]["name"],
                             "robotframework")

    def test_import_names_resolve_to_installed_distributions(self):
        from rf_explorer.sbom.core import library_providers
        self.assertIn("robotframework", [name.casefold() for name in library_providers(Path(sys.executable), "robot")])
        self.assertEqual(library_providers(Path(sys.executable), "definitely_not_installed_library_xyz"), [])

    def test_missing_library_and_dependency_fail(self):
        with self.assertRaises(ReportError):
            select_library(fixture(), "missing")
        bom = fixture()
        bom["dependencies"][0]["dependsOn"].append("missing")
        with self.assertRaises(ReportError):
            select_library(bom, "my-app")

    def test_missing_environment(self):
        with self.assertRaises(ReportError):
            resolve_python(Path(tempfile.gettempdir()) / "no-such-env-sbom-reporter")

    @unittest.skipIf(sys.platform == "win32", "Unix venvs use executable symlinks")
    def test_manual_venv_interpreter_preserves_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "venv"
            executable = root / "bin" / "python"
            executable.parent.mkdir(parents=True)
            executable.symlink_to(sys.executable)
            (root / "pyvenv.cfg").touch()
            self.assertEqual(resolve_python(root), executable)
            self.assertEqual(resolve_python(executable), executable)

    def test_environment_name_for_conda_and_venv_interpreters(self):
        self.assertEqual(environment_name(Path("miniconda", "envs", "robot75", "python.exe")), "robot75")
        self.assertEqual(environment_name(Path("project", ".venv", "Scripts", "python.exe")), ".venv")

    def test_inventory_excludes_packages_injected_by_pythonpath(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "venv"
            venv.EnvBuilder().create(target)
            python = resolve_python(target)
            site_packages = Path(subprocess.check_output(
                [str(python), "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                text=True,
            ).strip())
            injected = root / "injected"
            for name in ("Faker", "pip"):
                for directory, version in ((site_packages, "1.0"), (injected, "99.0")):
                    metadata = directory / f"{name.lower()}-{version}.dist-info"
                    metadata.mkdir(parents=True)
                    (metadata / "METADATA").write_text(
                        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="utf-8"
                    )
            with patch.dict(os.environ, {"PYTHONPATH": str(injected)}):
                bom = collect(python, None, None, 60)
            self.assertEqual({(c["name"].lower(), c["version"]) for c in bom["components"]},
                             {("faker", "1.0"), ("pip", "1.0")})

    def test_no_audit_and_format_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_reports(fixture(), None, Path(tmp), ["html", "json"])
            self.assertEqual({p.suffix for p in paths}, {".html", ".json"})
            html = (Path(tmp) / "sbom-report.html").read_text(encoding="utf-8")
            self.assertIn("Analyse des vulnérabilités non effectuée", html)
            self.assertIn("0/3 composants évalués", html)
            self.assertIn('<html lang="en">', html)
            self.assertIn('data-en="Installed version"', html)
            self.assertEqual(json.loads((Path(tmp) / "sbom.cdx.json").read_text(encoding="utf-8")), fixture())
            self.assertFalse((Path(tmp) / "vulnerabilities.json").exists())

    def test_html_uses_audit_languages_for_controls_and_report_sections(self):
        from rf_explorer.audit.exporters.i18n import LANGUAGES

        audit = {"dependencies": [{"name": "dep", "version": "2",
                                   "vulns": [{"id": "test", "fix_versions": ["3"]}]}]}
        with tempfile.TemporaryDirectory() as tmp:
            [report] = write_reports(fixture(), audit, Path(tmp), ["html"])
            html = report.read_text(encoding="utf-8")
        self.assertEqual(tuple(re.findall(r'class="lang-option[^"]*" data-lang="([^"]+)"', html)), LANGUAGES)
        self.assertIn('data-lang="en" lang="en" aria-pressed="true"', html)
        self.assertIn('data-fi="Korjausten vaikutus"', html)
        self.assertIn('data-it="Analisi delle vulnerabilità"', html)
        self.assertIn('data-label-nl="Geïnstalleerde versie"', html)
        self.assertIn('data-placeholder-pt-br="Componente, CVE, aviso…"', html)
        self.assertIn('data-pt-pt="componentes apresentados"', html)

    def test_reports_deduplicate_escape_and_formula_protection(self):
        bom = fixture()
        bom["components"][0]["description"] = "<script>alert(1)</script>"
        bom["components"][1]["description"] = "=1+1"
        vulnerability = {
            "id": "CVE-TEST", "aliases": ["GHSA-test"], "fix_versions": ["3"],
            "description": "<script>bad</script>" + " long description" * 30,
        }
        audit = {"dependencies": [
            {"name": "my-app", "version": "1", "vulns": [vulnerability, copy.deepcopy(vulnerability)]},
            {"name": "dep", "version": "2", "vulns": []},
            {"name": "pip", "version": "3", "skip_reason": "Unavailable", "vulns": []},
        ], "metadata": {"service": "PyPI", "tool_version": "test", "completed_at": "test"}}
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_reports(bom, audit, Path(tmp), ["html", "excel", "json"])
            self.assertEqual(len(paths), 4)
            html = (Path(tmp) / "sbom-report.html").read_text(encoding="utf-8")
            self.assertIn("2/3 composants évalués", html)
            self.assertIn("1 avis distincts", html)
            self.assertNotIn("<script>bad", html)
            book = load_workbook(Path(tmp) / "sbom-report.xlsx")
            self.assertEqual(book["Vulnerabilities"].max_row, 2)
            self.assertEqual(book["Audit coverage"].max_row, 4)
            formula = next(r[4] for r in book["Components"].iter_rows(min_row=2) if r[0].value == "dep")
            self.assertEqual(formula.value, "=1+1")
            self.assertEqual(formula.data_type, "s")
            book.close()

    def test_invalid_formats_and_timeout(self):
        with self.assertRaises(ReportError):
            generate(formats=[])
        with self.assertRaises(ReportError):
            generate(timeout=0)

    def test_html_remediation_impact_hides_clean_targets(self):
        clean = {"name": "clean-target", "installed": "1", "target": "2",
                 "advisories": ["A"], "status": "no_conflict", "new": [], "existing": []}
        existing = dict(clean, name="existing-conflict", existing=["consumer 1: existing-conflict<1 [1]"])
        for rows in ([clean], [clean, existing]):
            with self.subTest(rows=rows), tempfile.TemporaryDirectory() as tmp:
                [report] = write_reports(fixture(), {"dependencies": []}, Path(tmp), ["html"], impact=rows)
                section = report.read_text(encoding="utf-8").split('<section id="remediation-impact">', 1)[1]
                section = section.split("</section>", 1)[0]
                self.assertNotIn("clean-target", section)
                if existing in rows:
                    self.assertIn("existing-conflict", section)
                    self.assertIn('data-en="Blockers"', section)
                    self.assertIn('data-en="Existing conflicts"', section)
                else:
                    self.assertNotIn('id="impact-rows"', section)
                    self.assertIn("No remediation issues detected.", section)

    def test_html_remediation_impact_checks_each_target_against_full_environment(self):
        audit = {"dependencies": [
            {"name": "dep", "version": "2", "latest_version": "4", "vulns": [
                {"id": "A", "fix_versions": ["3", "4", "5", "6"]},
                {"id": "B", "fix_versions": ["3"]}, {"id": "C"},
            ]},
        ]}
        snapshot = {
            "markers": {"python_full_version": "3.12.9", "python_version": "3.12",
                        "sys_platform": "win32", "extra": ""},
            "packages": [
                ["dep", "2", []],
                ["consumer-outside-sbom", "1", ['DEP==2; sys_platform == "win32"']],
                ["already-broken", "1", ["dep<2"]],
                ["optional", "1", ['dep==2; extra == "testing"']],
            ],
        }
        releases = {
            "3": ("", {"requires_dist": ["missing>=1"]}),
            "4": ("", {"requires_python": ">=3.13"}),
            "5": ("not_found", {}),
            "6": ("release_unknown", {}),
        }
        with tempfile.TemporaryDirectory() as tmp, \
                patch("rf_explorer.sbom.core.collect", return_value=fixture()), \
                patch("rf_explorer.sbom.core.audit_bom", return_value=audit), \
                patch("rf_explorer.sbom.impact.run", return_value=SimpleNamespace(
                    returncode=0, stdout=json.dumps(snapshot))) as read_metadata, \
                patch("rf_explorer.sbom.impact._release", side_effect=lambda n, v, t: releases[v]) as lookup:
            target = Path(tmp) / "target-python.exe"
            target.touch()
            [report] = generate(target, output_dir=tmp, formats=["html"], audit=True)
            html = report.read_text(encoding="utf-8")
            self.assertEqual(read_metadata.call_args.args[0][:4], [str(target), "-I", "-B", "-c"])
            self.assertEqual(lookup.call_count, 4)
        impact = html.split('<section id="remediation-impact">', 1)[1]
        self.assertIn(">Remediation impact</span>", impact)
        self.assertIn('data-fr="Impact des mises à jour"', impact)
        self.assertRegex(impact, r'<td data-label="Target version"[^>]*>4 <span class="latest-note">')
        self.assertRegex(impact, r'<td data-label="Target version"[^>]*>3</td>')
        self.assertEqual(impact.count('class="latest-note"'), 1)
        self.assertIn("A<br>B", impact)
        self.assertIn("consumer-outside-sbom 1: DEP==2 [3]", impact)
        self.assertIn("missing&gt;=1 [—]", impact)
        self.assertIn("already-broken 1: dep&lt;2 [2]", impact)
        self.assertNotIn("already-broken 1: dep&lt;2 [3]", impact)
        self.assertNotIn("optional 1:", impact)
        for label in ("No fix listed", "Release not found on PyPI", "PyPI metadata unavailable",
                      "Incompatible Python version"):
            self.assertIn(f">{label}</span>", impact)

    def test_impact_no_new_conflict_does_not_hide_existing_constraint(self):
        from rf_explorer.sbom.impact import analyze_impact

        audit = {"dependencies": [{"name": "dep", "version": "2", "latest_version": "3",
                                   "vulns": [{"id": "A", "fix_versions": ["3"]}]}]}
        snapshot = {"markers": {"python_full_version": "3.12.9", "extra": ""},
                    "packages": [["dep", "2", []], ["consumer", "1", ["dep<2"]]]}
        with patch("rf_explorer.sbom.impact.run", return_value=SimpleNamespace(
                returncode=0, stdout=json.dumps(snapshot))), \
                patch("rf_explorer.sbom.impact._release", return_value=("", {})):
            [row] = analyze_impact(audit, Path("python"), 10)
        self.assertEqual(row["status"], "no_conflict")
        self.assertEqual(row["new"], [])
        self.assertEqual(row["existing"], ["consumer 1: dep<2 [2]"])

    def test_impact_ignores_equivalent_metadata_and_scopes_real_ambiguity(self):
        from rf_explorer.sbom.impact import analyze_impact

        audit = {"dependencies": [
            {"name": name, "version": "1", "latest_version": "2", "vulns": [
                {"id": "A", "fix_versions": ["2"]}, {"id": "B", "fix_versions": ["2.0"]},
            ]} for name in ("clean", "dep", "ambiguous")
        ]}
        snapshot = {"markers": {"python_full_version": "3.12.9", "extra": ""},
                    "packages": [
                        ["clean", "1", ["support >= 1"]],
                        ["clean", "1.0", ["support>=1"]],
                        ["support", "1", []],
                        ["dep", "1", []],
                        ["ambiguous", "1", ["dep<2"]],
                        ["ambiguous", "2", ["dep>=1"]],
                    ]}
        with patch("rf_explorer.sbom.impact.run", return_value=SimpleNamespace(
                returncode=0, stdout=json.dumps(snapshot))), \
                patch("rf_explorer.sbom.impact._release", return_value=("", {})) as lookup:
            rows = analyze_impact(audit, Path("python"), 10)
        self.assertEqual([(row["name"], row["status"]) for row in rows],
                         [("ambiguous", "environment_unknown"), ("clean", "no_conflict"),
                          ("dep", "incomplete")])
        self.assertEqual([row["new"] for row in rows], [[], [], []])
        self.assertTrue(all(row["advisories"] == ["A", "B"] for row in rows))
        self.assertEqual(lookup.call_count, 2)

    def test_cli_error_exit(self):
        with patch("rf_explorer.sbom.cli.generate", side_effect=ReportError("failure")), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--library", "missing"]), 2)

    def test_cli_logo_and_output_paths(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("rf_explorer.sbom.cli.generate", return_value=[Path("report.html")]), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(main(["--library", "example"]), 0)
        self.assertIn(ASCII_LOGO, stderr.getvalue())
        self.assertEqual(stdout.getvalue(), "report.html\n")

    def test_cli_help_uses_rf_explorer_program_name(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit) as exit_status:
            main(["--help"])
        self.assertEqual(exit_status.exception.code, 0)
        self.assertIn("usage: rf-explorer sbom", stdout.getvalue())

    def test_non_pypi_is_not_evaluated(self):
        with patch("rf_explorer.sbom.core.importlib.metadata.version", return_value="test"):
            audit = audit_bom({"components": [{"name": "local", "version": "1"}]}, 10)
        self.assertEqual(audit["dependencies"][0]["skip_reason"], "No versioned PyPI PURL")

    def test_audit_exact_versions_and_vulnerability_exit_code(self):
        bom = {"components": [{"name": "dep", "version": "2", "purl": "pkg:pypi/dep@2"}]}

        def subprocess_run(command, timeout):
            self.assertIn("--disable-pip", command)
            self.assertIn("--no-deps", command)
            requirements = Path(command[command.index("-r") + 1])
            self.assertEqual(requirements.read_text(encoding="utf-8"), "dep==2")
            output = Path(command[command.index("--output") + 1])
            output.write_text(json.dumps({"dependencies": [
                {"name": "dep", "version": "2", "vulns": [{"id": "CVE-TEST"}]}
            ]}), encoding="utf-8")
            return SimpleNamespace(returncode=1, stderr="", stdout="")

        with patch("rf_explorer.sbom.core.importlib.metadata.version", return_value="test"), \
                patch("rf_explorer.sbom.core.run", side_effect=subprocess_run), \
                patch("rf_explorer.sbom.core.fetch_osv", return_value={}), \
                patch("rf_explorer.sbom.core.fetch_pypi_latest", return_value="2.1") as latest:
            result = audit_bom(bom, 10)
        self.assertEqual(result["dependencies"][0]["vulns"][0]["id"], "CVE-TEST")
        self.assertEqual(result["dependencies"][0]["vulns"][0]["severity"]["level"], "UNKNOWN")
        self.assertEqual(result["dependencies"][0]["latest_version"], "2.1")
        latest.assert_called_once_with("dep", 10)

    def test_severity_uses_published_cvss_and_github_levels_only(self):
        records = {
            "GHSA-crit": {"severity": [{"type": "CVSS_V4", "score": "CVSS:4.0/AV:N/AC:H/AT:P/PR:N/UI:N/VC:H/VI:H/VA:N/SC:N/SI:N/SA:N"}],
                          "database_specific": {"severity": "CRITICAL"}},
            "GHSA-mod": {"database_specific": {"severity": "MODERATE"}},
            "PYSEC-v3": {"severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"}]},
        }
        calls = []

        def fetch(identifier, timeout):
            calls.append(identifier)
            if identifier not in records:
                raise OSError("404")
            return records[identifier]

        critical = advisory_severity({"id": "PYSEC-1", "aliases": ["CVE-1", "GHSA-crit"]}, 5, fetch)
        self.assertEqual((critical["level"], critical["score"]), ("CRITICAL", 9.1))
        self.assertEqual(calls, ["GHSA-crit"])
        self.assertEqual(advisory_severity({"id": "GHSA-mod"}, 5, fetch)["level"], "MEDIUM")
        self.assertEqual(advisory_severity({"id": "PYSEC-v3"}, 5, fetch)["score"], 7.5)
        unknown = advisory_severity({"id": "PYSEC-none", "aliases": ["CVE-2"]}, 5, fetch)
        self.assertEqual((unknown["level"], unknown["score"], unknown["source"]), ("UNKNOWN", None, None))

    def test_report_shows_severity_score_and_unknown(self):
        audit = {"dependencies": [
            {"name": "my-app", "version": "1", "vulns": [
                {"id": "A", "severity": {"level": "CRITICAL", "score": 9.1, "source": "OSV"}},
                {"id": "B", "severity": {"level": "UNKNOWN", "score": None, "source": None}}]},
            {"name": "dep", "version": "2", "vulns": []}, {"name": "pip", "version": "3", "vulns": []},
        ], "metadata": {}}
        with tempfile.TemporaryDirectory() as tmp:
            write_reports(fixture(), audit, Path(tmp), ["html", "excel"])
            html = (Path(tmp) / "sbom-report.html").read_text(encoding="utf-8")
            self.assertIn("Critical (9.1)", html)
            self.assertIn('data-en="Unknown"', html)
            self.assertIn('data-severity-rank="0" aria-pressed="false">1 Critical</button>', html)
            self.assertIn('data-severity-rank="1" aria-pressed="false">0 High</button>', html)
            self.assertIn('data-severity-rank="4" aria-pressed="false">1 Unknown</button>', html)
            self.assertNotIn("Not provided by source", html)
            book = load_workbook(Path(tmp) / "sbom-report.xlsx")
            severities = [row[4].value for row in book["Vulnerabilities"].iter_rows(min_row=2)]
            book.close()
        self.assertEqual(severities, ["Critical (9.1)", "Unknown"])

    def test_report_marks_fix_version_that_is_latest_on_pypi(self):
        audit = {"dependencies": [
            {"name": "my-app", "version": "1", "latest_version": "2.0", "vulns": [
                {"id": "A", "severity": {"level": "HIGH", "score": 7.5, "source": "OSV"},
                 "fix_versions": ["1.9", "2.0"]}]},
            {"name": "dep", "version": "2", "vulns": []}, {"name": "pip", "version": "3", "vulns": []},
        ], "metadata": {}}
        with tempfile.TemporaryDirectory() as tmp:
            write_reports(fixture(), audit, Path(tmp), ["html"])
            html = (Path(tmp) / "sbom-report.html").read_text(encoding="utf-8")
        self.assertEqual(html.count('class="latest-note"'), 1)
        self.assertIn("2.0", html)
        self.assertNotIn("@@", html)
        self.assertIn('data-component="my-app"', html)
        self.assertIn('id="vulnerability-component"', html)
        self.assertIn('<strong id="vulnerability-numbers"></strong>', html)

    def test_audit_incomplete_coverage_fails(self):
        bom = {"components": [{"name": "dep", "version": "2", "purl": "pkg:pypi/dep@2"}]}

        def subprocess_run(command, timeout):
            Path(command[command.index("--output") + 1]).write_text('{"dependencies": []}', encoding="utf-8")
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        with patch("rf_explorer.sbom.core.importlib.metadata.version", return_value="test"), \
                patch("rf_explorer.sbom.core.run", side_effect=subprocess_run):
            with self.assertRaisesRegex(ReportError, "Incomplete audit coverage"):
                audit_bom(bom, 10)

    def test_same_distribution_is_audited_once_per_version_and_reported(self):
        bom = fixture()
        bom["components"] = [
            {"name": "attrs", "version": version, "bom-ref": ref, "purl": f"pkg:pypi/attrs@{version}"}
            for ref, version in (("a", "22.2.0"), ("b", "25.3.0"), ("c", "25.3.0"))
        ]
        bom["dependencies"] = []
        batches = []

        def subprocess_run(command, timeout):
            pins = Path(command[command.index("-r") + 1]).read_text(encoding="utf-8").splitlines()
            batches.append(pins)
            deps = []
            for pin in pins:
                name, version = pin.split("==")
                deps.append({"name": name, "version": version,
                             "vulns": [{"id": "CVE-TEST"}] if version == "22.2.0" else []})
            output = Path(command[command.index("--output") + 1])
            output.write_text(json.dumps({"dependencies": deps}), encoding="utf-8")
            return SimpleNamespace(returncode=int(any(e["vulns"] for e in deps)), stderr="", stdout="")

        with patch("rf_explorer.sbom.core.importlib.metadata.version", return_value="test"), \
                patch("rf_explorer.sbom.core.run", side_effect=subprocess_run), \
                patch("rf_explorer.sbom.core.fetch_osv", return_value={}), \
                patch("rf_explorer.sbom.core.fetch_pypi_latest", return_value="25.3.0"):
            audit = audit_bom(bom, 10)
        self.assertEqual(batches, [["attrs==22.2.0"], ["attrs==25.3.0"]])
        self.assertEqual([(e["version"], bool(e["vulns"])) for e in audit["dependencies"]],
                         [("22.2.0", True), ("25.3.0", False)])
        with tempfile.TemporaryDirectory() as tmp:
            [report] = write_reports(bom, audit, Path(tmp), ["html"])
            html = report.read_text(encoding="utf-8")
        self.assertIn("Multiple installed versions: attrs (22.2.0, 25.3.0).", html)
        self.assertIn("3/3 components evaluated", html)


if __name__ == "__main__":
    unittest.main()
