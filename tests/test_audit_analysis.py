import json
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import redirect_stdout

from rf_explorer.audit import analysis
from rf_explorer.audit import cli as audit_cli
from rf_explorer.audit.cli import build_parser, execute_audit
from rf_explorer.audit.core import AuditResult
from rf_explorer.audit.exporters.html import _analysis_panel, export_html


class RobocopAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        (self.root / "suite.robot").write_text("*** Test Cases ***\nExample\n    No Operation\n", encoding="utf-8")

    def test_collect_robocop_normalizes_json_without_leaving_report_files(self):
        cache_paths = []
        raw = [{
            "severity": "W", "rule_id": "0201", "rule_name": "rule-name",
            "description": "A lint warning", "source": str(self.root / "suite.robot"),
            "line": 4, "column": 2,
        }]

        def run(command, **kwargs):
            self.assertNotIn("--config", command)
            self.assertNotIn("--ignore-file-config", command)
            self.assertIn("--no-cache", command)
            cache_path = Path(command[command.index("--cache-dir") + 1])
            self.assertTrue(cache_path.is_absolute())
            self.assertNotIn(self.root, cache_path.parents)
            cache_path.mkdir()
            (cache_path / "cache-entry").write_text("temporary", encoding="utf-8")
            cache_paths.append(cache_path)
            output_option = next(value for value in command if value.startswith("json_report.output_path="))
            output_path = Path(output_option.split("=", 1)[1])
            self.assertEqual(output_path.parent, cache_path.parent)
            output_path.write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(kwargs["cwd"], str(self.root))
            return SimpleNamespace(returncode=0)

        with patch.object(analysis, "default_robocop_config_path", return_value=self.root / "no-default.toml"), \
            patch.object(analysis.subprocess, "run", side_effect=run):
            report = analysis.collect_robocop(str(self.root))

        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["findings"][0]["file"], "suite.robot")
        self.assertEqual(report["findings"][0]["severity"], "W")
        self.assertEqual(list(self.root.iterdir()), [self.root / "suite.robot"])
        self.assertEqual(len(cache_paths), 1)
        self.assertFalse(cache_paths[0].parent.exists())

    def test_robocop_temporary_cache_is_removed_on_failure(self):
        for failure in ("timeout", "process-error", "missing-json", "invalid-json"):
            with self.subTest(failure=failure):
                cache_paths = []

                def run(command, **kwargs):
                    cache_path = Path(command[command.index("--cache-dir") + 1])
                    self.assertNotIn(self.root, cache_path.parents)
                    cache_path.mkdir()
                    (cache_path / "cache-entry").write_text("temporary", encoding="utf-8")
                    cache_paths.append(cache_path)
                    if failure == "timeout":
                        raise analysis.subprocess.TimeoutExpired(command, 1)
                    if failure == "process-error":
                        raise OSError("Cannot run Robocop")
                    if failure == "invalid-json":
                        output_option = next(value for value in command if value.startswith("json_report.output_path="))
                        Path(output_option.split("=", 1)[1]).write_text("not json", encoding="utf-8")
                    return SimpleNamespace(returncode=1)

                with patch.object(analysis.importlib.metadata, "version", return_value="8.0.0"), \
                        patch.object(analysis.subprocess, "run", side_effect=run):
                    report = analysis.collect_robocop(str(self.root), timeout=1)
                self.assertEqual(report["status"], "error")
                self.assertEqual(len(cache_paths), 1)
                self.assertFalse(cache_paths[0].parent.exists())
                self.assertEqual(list(self.root.iterdir()), [self.root / "suite.robot"])

    def test_without_explicit_option_leaves_discovery_to_robocop_without_personal_config(self):
        config = self.root / "user-config" / "robocop.toml"
        config.parent.mkdir()
        config.write_text('[tool.robocop]\n', encoding="utf-8")
        (self.root / "robocop.toml").write_text('[tool.robocop.lint]\nselect = ["line-too-long"]\n', encoding="utf-8")
        (self.root / "pyproject.toml").write_text('[tool.robocop.lint]\nselect = ["line-too-long"]\n', encoding="utf-8")

        def run(command, **kwargs):
            self.assertNotIn("--config", command)
            self.assertNotIn("--ignore-file-config", command)
            output_option = next(value for value in command if value.startswith("json_report.output_path="))
            Path(output_option.split("=", 1)[1]).write_text("[]", encoding="utf-8")
            return SimpleNamespace(returncode=0)

        with patch.object(analysis.importlib.metadata, "version", return_value="8.0.0"), \
                patch.object(analysis, "default_robocop_config_path", return_value=config) as personal_config, \
                patch.object(analysis.subprocess, "run", side_effect=run):
            report = analysis.collect_robocop(str(self.root))
        self.assertEqual(report["status"], "complete")
        personal_config.assert_not_called()

    def test_explicit_robocop_config_overrides_project_discovery(self):
        config = self.root / "robocop.toml"
        config.write_text('[tool.robocop.lint]\nconfigure = ["line-too-long.line_length=80"]\n', encoding="utf-8")

        def run(command, **kwargs):
            config_index = command.index("--config")
            self.assertEqual(command[config_index + 1], str(config))
            self.assertNotIn("--ignore-file-config", command)
            output_option = next(value for value in command if value.startswith("json_report.output_path="))
            Path(output_option.split("=", 1)[1]).write_text("[]", encoding="utf-8")
            return SimpleNamespace(returncode=0)

        with patch.object(analysis.importlib.metadata, "version", return_value="8.0.0"), patch.object(analysis.subprocess, "run", side_effect=run):
            report = analysis.collect_robocop(str(self.root), config="robocop.toml")

        self.assertEqual(report["status"], "complete")

    def test_missing_explicit_robocop_config_uses_standard_discovery(self):
        def run(command, **kwargs):
            self.assertNotIn("--ignore-file-config", command)
            self.assertNotIn("--config", command)
            output_option = next(value for value in command if value.startswith("json_report.output_path="))
            Path(output_option.split("=", 1)[1]).write_text("[]", encoding="utf-8")
            return SimpleNamespace(returncode=0)

        with patch.object(analysis.importlib.metadata, "version", return_value="8.0.0"), patch.object(analysis.subprocess, "run", side_effect=run) as run_mock:
            report = analysis.collect_robocop(str(self.root), config="missing-robocop.toml")
        run_mock.assert_called_once()
        self.assertEqual(report["status"], "complete")
        self.assertIn("missing-robocop.toml", report["message"])
        self.assertIn("standard configuration discovery", report["message"])

    def test_audit_cli_can_export_robocop_without_a_full_scan(self):
        output = self.root / "robocop.json"
        config = self.root / "custom.toml"
        config.touch()
        findings = [{"file": "suite.robot", "line": 2, "description": "Example warning"}]
        lint = {"status": "complete", "message": "", "findings": findings}
        args = build_parser().parse_args([
            "--path", str(self.root), "--export-robocop", str(output), "--config", config.name,
        ])

        with patch.object(analysis, "collect_robocop", return_value=lint) as collect:
            self.assertEqual(execute_audit(args), 0)

        collect.assert_called_once_with(str(self.root), enabled=True, config=config.name)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {
            "format": "rf-explorer-robocop-v1", "project": str(self.root), "config": str(config),
            **lint,
        })

    def test_graph_export_links_workspace_files_without_copying_source(self):
        (self.root / "suite.robot").write_text(
            "*** Settings ***\nResource    common.resource\nLibrary    Collections\n\n"
            "*** Test Cases ***\nExample\n    [Tags]    smoke\n    Greet\n", encoding="utf-8",
        )
        (self.root / "common.resource").write_text(
            "*** Variables ***\n${BASE}    value\n\n*** Keywords ***\nGreet\n    Log    source-only-message\n",
            encoding="utf-8",
        )
        output = self.root / "graphs.json"
        args = build_parser().parse_args([
            "--path", str(self.root), "--export-graphs", str(output), "--no-executions",
            "--variables",
        ])

        with redirect_stdout(io.StringIO()):
            self.assertEqual(execute_audit(args), 0)

        raw = output.read_text(encoding="utf-8")
        result = json.loads(raw)
        self.assertNotIn("source-only-message", raw)
        architecture = result["architecture"]
        self.assertTrue(any(edge["from"] == "f:suite.robot" and edge["to"] == "f:common.resource"
                            for edge in architecture["edges"]))
        self.assertTrue(any(node["kind"] == "library" and node["label"] == "Collections"
                            for node in architecture["nodes"]))
        graph = result["files"]["suite.robot"]
        self.assertTrue(any(node["kind"] == "test" and node["label"] == "Example" and node["line"] == 6
                            for node in graph["nodes"]))
        self.assertTrue(any(node.get("path") == "common.resource" and node["label"] == "Greet" and node["line"] == 5
                            for node in graph["nodes"]))

        inventory = result["inventory"]
        test = inventory["suites"][0]["tests"][0]
        self.assertEqual((test["name"], test["line"], test["tags"]), ("Example", 6, ["smoke"]))
        self.assertEqual(test["calls"], [{
            "name": "Greet", "count": 1, "kind": "user", "path": "common.resource", "line": 5,
        }])
        self.assertEqual(inventory["keywords"][0]["calls"][0]["name"], "Log")
        self.assertEqual(inventory["keywords"][0]["calls"][0]["site"], {"path": "common.resource", "line": 6, "column": 5})
        self.assertEqual((inventory["variables"][0]["name"], inventory["variables"][0]["line"]), ("${BASE}", 2))
        self.assertEqual(inventory["tags"][0]["name"], "smoke")
        library = inventory["libraries"][0]
        self.assertEqual(library["site"], {"path": "suite.robot", "line": 3, "column": 12})
        self.assertTrue(library["external"] and library["path"].endswith("Collections.py") and library["line"] > 1)
        self.assertIn(library["path"], result["external"])
        self.assertTrue(all(os.path.isabs(path) for path in result["external"]))

    def test_graph_export_lists_run_artifacts_and_results_for_the_inventory(self):
        (self.root / "suite.robot").write_text("*** Test Cases ***\nExample\n    Log    hi\n", encoding="utf-8")
        results = self.root / "results"
        results.mkdir()
        (results / "output.xml").write_text(
            '<robot generated="2026-01-02T03:04:05.000000"><suite name="Suite">'
            '<test name="A"><status status="PASS"/></test><test name="B"><status status="FAIL"/></test>'
            "</suite></robot>", encoding="utf-8")
        for name in ("log.html", "report.html"):
            (results / name).write_text("<html></html>", encoding="utf-8")
        output = self.root / "graphs.json"
        args = build_parser().parse_args(["--path", str(self.root), "--export-graphs", str(output)])

        with redirect_stdout(io.StringIO()):
            self.assertEqual(execute_audit(args), 0)

        inventory = json.loads(output.read_text(encoding="utf-8"))["inventory"]
        executions = inventory["executions"]
        self.assertEqual((executions["total"], executions["pass"], executions["fail"], executions["skip"], executions["runs"]),
                         (2, 1, 1, 0, 1))
        self.assertEqual(executions["last_run"], "2026-01-02T03:04:05.000000")
        self.assertEqual([(item["path"], item["type"]) for item in executions["artifacts"]],
                         [("results/log.html", "log"), ("results/output.xml", "output"), ("results/report.html", "report")])
        self.assertEqual(inventory["summary"]["executions"], 2)

    def test_installed_package_resources_are_recognized_as_libraries(self):
        package_file = self.root / "site" / "Pkg-keywords" / "Common.resource"
        package_file.parent.mkdir(parents=True)
        package_file.write_text("*** Keywords ***\nShared\n    Log    x\n", encoding="utf-8")
        (self.root / "project").mkdir()
        (self.root / "project" / "a.robot").write_text(
            "*** Settings ***\nResource    Pkg-keywords/Common.resource\nResource    nowhere/Missing.resource\n\n"
            "*** Test Cases ***\nOne\n    Shared\n", encoding="utf-8")
        (self.root / "project" / "b.resource").write_text(
            "*** Settings ***\nResource    Pkg-keywords/Common.resource\n", encoding="utf-8")
        output = self.root / "graphs.json"
        args = build_parser().parse_args(["--path", str(self.root / "project"), "--export-graphs", str(output), "--no-executions"])

        def installed(value):
            return ("Pkg-Keywords", str(package_file)) if str(value).replace("\\", "/") == "Pkg-keywords/Common.resource" else None

        with patch("rf_explorer.audit.exporters.html._installed_resource", installed), \
                patch("rf_explorer.audit.exporters.graphs._installed_resource", installed), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(execute_audit(args), 0)

        result = json.loads(output.read_text(encoding="utf-8"))
        inventory = result["inventory"]
        packaged = next(item for item in inventory["libraries"] if item["name"] == "Pkg-keywords/Common.resource")
        self.assertEqual((packaged["package"], packaged["path"], packaged["external"], packaged["count"]),
                         ("Pkg-Keywords", str(package_file), True, 2))
        self.assertEqual(packaged["files"], ["a.robot", "b.resource"])
        self.assertIn(str(package_file), result["external"])
        self.assertEqual([item["name"] for item in inventory["resources"]], ["nowhere/Missing.resource"])
        self.assertEqual(inventory["summary"]["libraries"], len(inventory["libraries"]))
        node = next(item for item in result["architecture"]["nodes"] if item["label"] == "Pkg-keywords/Common.resource")
        self.assertEqual((node["kind"], node["path"], node["package"]), ("library", str(package_file), "Pkg-Keywords"))

    def test_audit_can_resolve_libraries_with_another_environment(self):
        import venv
        folder = self.root / "other-venv"
        venv.create(folder, with_pip=False)
        project = self.root / "project"
        project.mkdir()
        (project / "a.robot").write_text("*** Test Cases ***\nOne\n    Log    hi\n", encoding="utf-8")
        output = self.root / "graphs.json"
        from rf_explorer.audit.cli import run_cli
        with redirect_stdout(io.StringIO()):
            code = run_cli(["--path", str(project), "--export-graphs", str(output), "--no-executions", f"--target={folder}"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["inventory"]["suites"][0]["path"], "a.robot")
        with redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(run_cli(["--path", str(project), "--export-graphs", str(output), f"--target={project}"]), 2)
        self.assertIn("Choose a virtual environment", printed.getvalue())

    def test_audit_cli_accepts_config_and_alias(self):
        for option in ("--config", "--robocop-config"):
            with self.subTest(option=option):
                args = build_parser().parse_args([
                    "--path", str(self.root), "--tests", option, "custom-robocop.toml",
                ])
                self.assertEqual(args.robocop_config, "custom-robocop.toml")

    def test_audit_cli_passes_explicit_config_to_robocop_collector(self):
        args = build_parser().parse_args([
            "--path", str(self.root), "--tests", "--export-html", str(self.root / "report.html"),
            "--config", "custom-robocop.toml",
        ])
        with patch("rf_explorer.audit.cli.Collector.run"), \
            patch("rf_explorer.audit.analysis.collect_robocop", return_value={"status": "complete", "findings": []}) as collect, \
                patch("rf_explorer.audit.cli.export_html"), redirect_stdout(io.StringIO()):
            result = execute_audit(args)
        self.assertEqual(result, 0)
        collect.assert_called_once_with(str(self.root), enabled=True, config="custom-robocop.toml")

    def test_default_config_displays_and_opens_global_file_without_path(self):
        config = self.root / "user-config" / "robocop.toml"
        config.parent.mkdir()
        config.write_text('[tool.robocop]\ninclude = ["*.resource"]\n', encoding="utf-8")
        args = build_parser().parse_args(["--default-config"])
        with patch.object(analysis, "default_robocop_config_path", return_value=config), \
                patch.dict(os.environ, {"VISUAL": "mock-editor --wait"}), \
                patch.object(audit_cli.subprocess, "run") as editor, \
                patch.object(audit_cli, "Console") as console, redirect_stdout(io.StringIO()):
            result = execute_audit(args)
        self.assertEqual(result, 0)
        self.assertEqual(console.return_value.print.call_count, 2)
        self.assertIn(str(config), console.return_value.print.call_args_list[0].args[0])
        editor.assert_called_once_with(["mock-editor", "--wait", str(config)], check=False)

    def test_default_config_is_independent_of_project_path(self):
        global_config = self.root / "user-config" / "robocop.toml"
        project = self.root / "some-project"
        global_config.parent.mkdir()
        project.mkdir()
        global_config.write_text("[tool.robocop]\n", encoding="utf-8")
        project_config = project / "robocop.toml"
        project_config.write_text("[tool.robocop]\n", encoding="utf-8")
        args = build_parser().parse_args(["--path", str(project), "--default-config"])
        with patch.object(analysis, "default_robocop_config_path", return_value=global_config), \
                patch.dict(os.environ, {"VISUAL": "mock-editor"}), \
                patch.object(audit_cli.subprocess, "run") as editor, \
                patch.object(audit_cli, "Console"), redirect_stdout(io.StringIO()):
            self.assertEqual(execute_audit(args), 0)
        editor.assert_called_once_with(["mock-editor", str(global_config)], check=False)

    def test_default_config_creates_global_template_when_absent(self):
        config = self.root / "user-config" / "robocop.toml"
        args = build_parser().parse_args(["--default-config"])
        with patch.object(analysis, "default_robocop_config_path", return_value=config), \
                patch.dict(os.environ, {"VISUAL": "mock-editor"}), \
                patch.object(audit_cli.subprocess, "run") as editor, redirect_stdout(io.StringIO()):
            result = execute_audit(args)
        self.assertEqual(result, 0)
        self.assertTrue(config.is_file())
        contents = config.read_text(encoding="utf-8")
        self.assertIn("[tool.robocop.lint]", contents)
        self.assertIn("too-many-calls-in-test-case.max_calls=20", contents)
        self.assertIn("number-of-returned-values.max_returns=7", contents)
        editor.assert_called_once_with(["mock-editor", str(config)], check=False)

    def test_default_config_keeps_builtin_rules_when_template_is_missing(self):
        config = self.root / "user-config" / "robocop.toml"
        args = build_parser().parse_args(["--default-config"])
        output = io.StringIO()
        with patch.object(analysis, "default_robocop_config_path", return_value=config), \
                patch.object(audit_cli, "_bundled_robocop_config_path", return_value=None), \
                patch.object(audit_cli.subprocess, "run") as editor, redirect_stdout(output):
            result = execute_audit(args)
        self.assertEqual(result, 0)
        self.assertFalse(config.exists())
        self.assertIn("built-in default rules", output.getvalue())
        editor.assert_not_called()

    def test_default_config_has_no_project_path_requirement(self):
        self.assertTrue(build_parser().parse_args(["--default-config"]).default_config)

    def test_disabled_and_unavailable_states_are_explicit(self):
        with patch.object(analysis.subprocess, "run") as run:
            disabled = analysis.collect_robocop(str(self.root), enabled=False)
        run.assert_not_called()
        self.assertEqual(disabled["status"], "disabled")

        with patch.object(analysis.importlib.metadata, "version", side_effect=analysis.importlib.metadata.PackageNotFoundError):
            unavailable = analysis.collect_robocop(str(self.root))
        self.assertEqual(unavailable["status"], "unavailable")

    def test_report_recommendations_use_audit_evidence_and_caveats(self):
        result = AuditResult()
        result.summary.update({"tests": 3, "suites": 1, "keywords": 2, "variables": 1})
        (self.root / "one.resource").write_text("*** Keywords ***\nShared Action\n    No Operation\n\nOther Action\n    No Operation\n", encoding="utf-8")
        (self.root / "two.resource").write_text("*** Keywords ***\nShared_Action\n    No Operation\n\nOther Action\n    No Operation\n", encoding="utf-8")
        result.files = [
            {"type": "suite", "suite_types": ["ddt"]},
            {"type": "keywords", "keyword_type": "user", "file": str(self.root / "one.resource"), "values": ["Shared Action"]},
            {"type": "keywords", "keyword_type": "user", "file": str(self.root / "two.resource"), "values": ["Shared_Action"]},
        ]
        result.tag_tests = {"smoke": [{"file": "suite.robot", "test": "Example"}]}
        robocop = {
            "status": "complete", "version": "8.0.0", "message": "",
            "findings": [
                {"severity": "E", "rule_id": "E001", "rule_name": "example", "description": "error", "file": "suite.robot", "line": 2},
                {"severity": "W", "rule_id": "W001", "rule_name": "warn", "description": "warning", "file": "suite.robot", "line": 3},
            ],
        }
        report = analysis.build_analysis(
            result, robocop,
            {"summary": {"orphan": 1, "unused": 0}, "nodes": []},
            str(self.root), "fr",
        )

        self.assertEqual(report["severity_counts"], {"E": 1, "W": 1, "I": 0})
        self.assertEqual(len(report["phases"]), 4)
        self.assertEqual(report["phases"][0]["items"][2]["priority"], "Élevée")
        self.assertEqual([metric["label"] for metric in report["metrics"]], [
            "Constats Robocop", "Erreurs", "Resources orphelines",
            "Noms de keywords en doublon", "Imports non résolus", "Avertissements", "Informations",
        ])
        self.assertEqual(len(report["duplicate_keywords"]), 1)
        self.assertEqual(len(report["duplicate_keywords"][0]["locations"]), 2)
        duplicate_locations = report["phases"][0]["items"][2]["details"][0]["locations"]
        self.assertEqual([location["line"] for location in duplicate_locations], [2, 2])
        self.assertEqual(report["metrics"][2]["value"], 1)
        self.assertEqual(report["orphan_count"], 1)
        flaky = next(item for phase in report["phases"] for item in phase["items"] if "attentes" in item["title"])
        self.assertIn("ne suffit pas", flaky["action"])

    def test_findings_table_splits_rule_id_and_links_location(self):
        panel = _analysis_panel({
            "status": "complete", "version": "8.0.0", "severity_counts": {"E": 1, "W": 0, "I": 0},
            "metrics": [], "phases": [], "rule_summary": [],
            "findings": [{
                "severity": "E", "rule_id": "SPC17", "rule_name": "bad-block-indent",
                "description": "Not enough indentation", "file": "suite.robot", "line": 12, "column": 4,
            }],
        }, "en")
        self.assertIn("<th>Rule ID</th><th>Rule name</th><th>Location</th>", panel)
        self.assertIn("SPC17", panel)
        self.assertIn("bad-block-indent", panel)
        self.assertIn("data-analysis-path='suite.robot' data-analysis-line='12'", panel)
        self.assertIn("suite.robot:12:4", panel)

    def test_overview_kpis_have_tooltips_filters_and_recommendation_targets(self):
        panel = _analysis_panel({
            "status": "complete", "version": "8.0.0", "severity_counts": {"E": 1, "W": 2, "I": 3},
            "metrics": [
                {"label": "Robocop findings", "value": 6, "action": "findings", "help": "All findings"},
                {"label": "Errors", "value": 1, "action": "findings", "severity": "E", "help": "Only errors"},
                {"label": "Orphan resources", "value": 2, "action": "imports-paths", "help": "Review orphan resources"},
                {"label": "Duplicate keyword names", "value": 4, "action": "duplicate-keywords", "help": "Review duplicate definitions"},
                {"label": "Unresolved imports", "value": 5, "action": "imports-paths", "help": "Review unresolved imports"},
                {"label": "Warnings", "value": 2, "action": "findings", "severity": "W", "help": "Only warnings"},
                {"label": "Info", "value": 3, "action": "findings", "severity": "I", "help": "Only info"},
            ],
            "phases": [{"title": "Initialization", "items": [
                {"title": "Stabilize imports", "priority": "High", "anchor": "imports-paths", "evidence": "", "action": "", "source": "", "details": []},
                {"title": "Remove duplicates", "priority": "High", "anchor": "duplicate-keywords", "evidence": "", "action": "", "source": "", "details": []},
            ]}],
            "rule_summary": [{"rule_id": "SPC17", "rule_name": "bad-block-indent", "severity": "W", "count": 12}], "findings": [],
        }, "en")
        self.assertIn("title='Only errors'", panel)
        self.assertIn("data-analysis-severity='E'", panel)
        self.assertIn("data-analysis-severity='W'", panel)
        self.assertIn("data-analysis-severity='I'", panel)
        self.assertIn("data-analysis-action='imports-paths'", panel)
        self.assertIn("data-analysis-action='duplicate-keywords'", panel)
        order = [panel.index(f">{label}</div>") for label in ("Errors", "Orphan resources", "Duplicate keyword names", "Unresolved imports", "Warnings", "Info")]
        self.assertEqual(order, sorted(order))
        self.assertIn("id='analysis-rec-imports-paths'", panel)
        self.assertIn("id='analysis-rec-duplicate-keywords'", panel)
        self.assertIn("data-analysis-query='SPC17'", panel)
        self.assertIn("onclick='filterAnalysisFromChip(this)'", panel)
        self.assertNotIn("analysis-orphan-block", panel)

    def test_recommendation_evidence_contains_clickable_source_details(self):
        result = AuditResult()
        (self.root / "one.resource").write_text("*** Keywords ***\nShared Action\n    No Operation\n\nOther Action\n    No Operation\n", encoding="utf-8")
        (self.root / "two.resource").write_text("*** Keywords ***\nShared_Action\n    No Operation\n\nOther Action\n    No Operation\n", encoding="utf-8")
        result.files = [
            {"type": "keywords", "keyword_type": "user", "file": str(self.root / "one.resource"), "values": ["Shared Action"]},
            {"type": "keywords", "keyword_type": "user", "file": str(self.root / "two.resource"), "values": ["Shared_Action"]},
        ]
        report = analysis.build_analysis(
            result, {"status": "complete", "version": "8.0.0", "findings": []},
            {
                "summary": {"orphan": 1, "unused": 0},
                "nodes": [
                    {"id": "u:missing.resource", "kind": "unresolved", "label": "missing.resource"},
                    {"id": "f:orphan.resource", "kind": "resource", "path": "orphan.resource", "flags": ["orphan"]},
                ],
                "edges": [{"from": "f:suite.robot", "to": "u:missing.resource"}],
            },
            str(self.root), "en",
        )
        orphan_section, import_section = report["phases"][0]["items"][:2]
        self.assertEqual(orphan_section["title"], "Orphan resources")
        self.assertEqual(import_section["title"], "Stabilize imports and resource paths")
        self.assertEqual(orphan_section["details"], report["orphan_resources"])
        self.assertEqual(report["metrics"][2]["action"], orphan_section["anchor"])
        imports = import_section["details"]
        self.assertEqual(len(imports), 1)
        self.assertEqual(imports[0]["locations"][0]["path"], "suite.robot")
        self.assertEqual(report["orphan_resources"][0]["locations"][0]["path"], "orphan.resource")
        self.assertEqual(report["orphan_count"], 1)
        panel = _analysis_panel(report, "en")
        self.assertIn("suite.robot", panel)
        self.assertIn("orphan.resource", panel)
        self.assertIn("data-analysis-path='orphan.resource'", panel)
        self.assertNotIn("analysis-orphan-block", panel)

        duplicates = report["phases"][0]["items"][2]["details"]
        self.assertEqual(len(duplicates), 1)
        self.assertEqual(duplicates[0]["label"], "Shared Action")
        self.assertEqual(len(duplicates[0]["locations"]), 2)
        self.assertEqual({location["line"] for location in duplicates[0]["locations"]}, {2})
        panel = _analysis_panel(report, "en")
        self.assertEqual(panel.count("<strong>Shared Action</strong>"), 1)
        self.assertIn("Files (2)", panel)
        self.assertIn("<details class='analysis-details'>", panel)
        self.assertIn("data-analysis-path='one.resource' data-analysis-line='2'", panel)

    def test_export_orders_tabs_and_renders_direct_rule_location(self):
        suite_path = self.root / "suite.robot"
        suite_path.write_text("*** Test Cases ***\nExample\n    No Operation\n", encoding="utf-8")
        result = AuditResult()
        result.files = [{
            "type": "suite", "file": str(suite_path), "suite_types": ["generic"],
            "tests": ["Example"], "test_count": 1,
        }]
        robocop = {
            "status": "complete", "version": "8.0.0", "message": "",
            "findings": [{
                "severity": "W", "rule_id": "SPC17", "rule_name": "bad-block-indent",
                "description": "Not enough indentation inside block.", "file": "suite.robot",
                "line": 3, "column": 5,
            }],
        }
        output = self.root / "report.html"
        export_html(result, str(output), scanned_path=str(self.root), analysis=robocop)
        html = output.read_text(encoding="utf-8")
        tab_order = [html.index(f'data-tab="{tab}"') for tab in ("audit", "repo", "analysis")]
        self.assertEqual(tab_order, sorted(tab_order))
        self.assertIn("<th>Rule ID</th><th>Rule name</th><th>Location</th>", html)
        self.assertIn("SPC17", html)
        self.assertIn("bad-block-indent", html)
        self.assertIn("data-analysis-path='suite.robot' data-analysis-line='3'", html)
        self.assertIn("Number(item.dataset.line) === lineNumber", html)
        self.assertIn("function activateAnalysisKpi(button)", html)
        self.assertIn('document.getElementById("analysis-severity").value = button.dataset.analysisSeverity || ""', html)
        self.assertIn('document.getElementById("analysis-findings-intro").scrollIntoView', html)
        self.assertIn('id="analysis-findings-intro" class="analysis-footnote"', html)
        self.assertIn('showReportTab(entry.tab || "audit")', html)
        self.assertIn("tab: originTab", html)
        self.assertIn("background:#eff6ff; color:#0969da", html)
        self.assertIn("text-decoration:none", html)
        self.assertIn("transform:translateY(-4px)", html)

    def test_centralization_recommendation_links_variables_resources_and_readme(self):
        variable_file = self.root / "config.yaml"
        resource_file = self.root / "shared.resource"
        readme_file = self.root / "README.md"
        for file in (variable_file, resource_file, readme_file):
            file.write_text("placeholder\n", encoding="utf-8")
        result = AuditResult()
        result.files = [{
            "type": "variables", "file": str(variable_file),
            "values": ["${BASE_URL} = https://example.test", "${TIMEOUT} = 10"],
        }]
        report = analysis.build_analysis(
            result, {"status": "complete", "version": "8.0.0", "findings": []},
            {"summary": {"orphan": 0, "unused": 0}, "nodes": [
                {"kind": "resource", "path": "shared.resource"},
            ]},
            str(self.root), "en",
        )
        details = report["phases"][0]["items"][4]["details"]
        self.assertEqual([item["label"] for item in details], ["Variable declarations", "Resource files", "Project documentation"])
        self.assertEqual([item["locations"][0]["path"] for item in details], ["config.yaml", "shared.resource", "README.md"])
        panel = _analysis_panel(report, "en")
        for path in ("config.yaml", "shared.resource", "README.md"):
            self.assertEqual(panel.count(f"data-analysis-path='{path}'"), 1)
    def test_no_collision_has_no_file_list_and_xray_evidence_lists_suites(self):
        (self.root / "shared.resource").write_text("*** Keywords ***\nOnly Here\n    No Operation\n", encoding="utf-8")
        result = AuditResult()
        result.summary["tests"] = 1
        result.files = [
            {"type": "keywords", "keyword_type": "user", "file": str(self.root / "shared.resource"), "values": ["Only Here"]},
            {"type": "suite", "file": str(self.root / "suite.robot"), "suite_types": ["generic"], "tests": ["Example"]},
        ]
        report = analysis.build_analysis(
            result, {"status": "complete", "version": "8.0.0", "findings": []},
            {"summary": {"orphan": 0, "unused": 0}, "nodes": []}, str(self.root), "en",
        )
        duplicates, xray = report["phases"][0]["items"][2:4]
        self.assertEqual(duplicates["evidence"], "No cross-file keyword-name collisions detected.")
        self.assertEqual(duplicates["details"], [])
        self.assertEqual(report["duplicate_keywords"], [])
        self.assertEqual(report["metrics"][3]["value"], 0)
        self.assertEqual([item["path"] for item in xray["details"][0]["locations"]], ["suite.robot"])
        self.assertEqual(xray["details"][0]["label"], "Test suites")
        self.assertIn("Files (1)", _analysis_panel(report, "en"))

    def test_secrets_section_reports_locations_but_never_values(self):
        fake = {"password": "Zx9-fake-pw", "user": "fake_user_42", "api": "fake-api-key-value", "yaml": "fake-yaml-pw"}
        (self.root / "login.resource").write_text(
            "*** Variables ***\n"
            f"${{USERNAME}}    {fake['user']}\n"
            f"${{PASSWORD}}    {fake['password']}\n"
            "${PASSWORD_FIELD}    id=password\n"
            "${TOKEN}    ${ENV_TOKEN}\n"
            "*** Keywords ***\n"
            "Log In\n"
            f"    Input Text    id=username    {fake['user']}\n"
            f"    Create Session    api    https://example.test    api_key={fake['api']}\n"
            "    Input Password    id=password    ${PASSWORD}\n",
            encoding="utf-8",
        )
        (self.root / "settings.yaml").write_text(f"database:\n  password: {fake['yaml']}\n  host: db\n", encoding="utf-8")
        (self.root / "config.py").write_text('PASSWORD = os.environ["PW"]\nSECRET = "py-fake-secret"\n', encoding="utf-8")
        (self.root / ".venv").mkdir()
        (self.root / ".venv" / "ignored.yaml").write_text("password: ignored\n", encoding="utf-8")

        found = {(item["path"], item["line"], item["kind"]) for item in analysis.find_secrets(str(self.root))}
        self.assertEqual(found, {
            ("login.resource", 2, "username"), ("login.resource", 3, "password"),
            ("login.resource", 8, "username"), ("login.resource", 9, "api_key"),
            ("settings.yaml", 2, "password"), ("config.py", 2, "secret"),
        })

        report = analysis.build_analysis(
            AuditResult(), {"status": "complete", "version": "8.0.0", "findings": []},
            {"summary": {"orphan": 0, "unused": 0}, "nodes": []}, str(self.root), "en",
        )
        item = report["phases"][0]["items"][5]
        self.assertEqual(item["title"], "Remove hard-coded secrets and credentials")
        self.assertEqual(item["priority"], "High")
        self.assertEqual([group["label"] for group in item["details"]],
                         ["Passwords", "API keys", "Secrets", "Usernames"])
        html = _analysis_panel(report, "en")
        self.assertIn("purge it from version history.<br>Matched values are never shown", html)
        self.assertNotIn("Input Text", html)
        self.assertIn("data-analysis-path='login.resource' data-analysis-line='3'", html)
        for value in fake.values():
            self.assertNotIn(value, html)
        self.assertNotIn("ignored.yaml", html)

    def test_unused_keywords_use_real_scan_and_ignore_calls_via_settings_prefix_and_self(self):
        from rf_explorer.audit.scanner.project_scanners import RobotScanner

        (self.root / "kw.resource").write_text(
            "*** Keywords ***\nUsed Keyword\n    No Operation\n\nUnused Keyword\n    No Operation\n\n"
            "Recursive Keyword\n    Recursive Keyword\n\nQualified Keyword\n    No Operation\n\n"
            "Setup Keyword\n    No Operation\n",
            encoding="utf-8",
        )
        (self.root / "suite.robot").write_text(
            "*** Settings ***\nResource    kw.resource\nSuite Setup    Setup Keyword\n\n"
            "*** Test Cases ***\nExample\n    Used Keyword\n    kw.Qualified Keyword\n",
            encoding="utf-8",
        )
        result = AuditResult()
        RobotScanner(keyword_mode="user").scan(str(self.root), result)
        report = analysis.build_analysis(
            result, {"status": "complete", "version": "8.0.0", "findings": []},
            {"summary": {"orphan": 0, "unused": 0}, "nodes": []}, str(self.root), "en",
        )
        item = report["phases"][1]["items"][1]
        self.assertEqual(item["title"], "Remove unused user keywords")
        self.assertEqual(item["evidence"], "2 user keyword(s) defined but never called, in 1 file(s).")
        self.assertEqual(
            [(loc["path"], loc["line"]) for loc in item["details"][0]["locations"]],
            [("kw.resource", 5), ("kw.resource", 8)],
        )
        labels = [loc["label"] for loc in item["details"][0]["locations"]]
        self.assertTrue(labels[0].startswith("kw.resource:5") and labels[0].endswith("Unused Keyword"))
        self.assertTrue(labels[1].startswith("kw.resource:8") and labels[1].endswith("Recursive Keyword"))
        panel = _analysis_panel(report, "en")
        self.assertIn("id='analysis-rec-unused-keywords'", panel)
        self.assertIn("data-analysis-path='kw.resource' data-analysis-line='5'", panel)

    def test_no_user_keywords_is_reported_as_not_scanned(self):
        report = analysis.build_analysis(
            AuditResult(), {"status": "complete", "version": "8.0.0", "findings": []},
            {"summary": {"orphan": 0, "unused": 0}, "nodes": []}, str(self.root), "fr",
        )
        item = report["phases"][1]["items"][1]
        self.assertEqual(item["evidence"], "Aucun keyword utilisateur analysé.")
        self.assertEqual(item["details"], [])

    def test_secrets_section_reports_clean_projects_as_medium(self):
        report = analysis.build_analysis(
            AuditResult(), {"status": "complete", "version": "8.0.0", "findings": []},
            {"summary": {"orphan": 0, "unused": 0}, "nodes": []}, str(self.root), "fr",
        )
        item = report["phases"][0]["items"][5]
        self.assertEqual(item["priority"], "Moyenne")
        self.assertEqual(item["details"], [])
        self.assertIn("Aucun identifiant en clair", item["evidence"])


if __name__ == "__main__":
    unittest.main()