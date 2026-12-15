import json
import shutil
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from rf_explorer import scanner
from rf_explorer.web.worker import _audit, _environment, _library, _robot_doc_html, _sbom, _search, validate_git_url

try:
    from fastapi.testclient import TestClient
    from rf_explorer.web.app import create_app
except ImportError:
    create_app = None


class TokenParser(HTMLParser):
    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "meta" and attributes.get("name") == "rf-token":
            self.token = attributes["content"]


@unittest.skipUnless(create_app, "Install lib-explorer[web] to test the web server")
class WebApplicationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "suite.robot").write_text(
            "*** Test Cases ***\nExample\n    No Operation\n", encoding="utf-8",
        )
        self.app = create_app(self.root / "jobs")
        self.client = self.enterContext(TestClient(self.app))
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        parser = TokenParser()
        parser.feed(response.text)
        self.headers = {"X-RF-Token": parser.token}

    def submit_without_queue(self, payload):
        with patch.object(self.app.state.jobs.executor, "submit"):
            response = self.client.post("/api/tasks", json=payload, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["id"]

    def test_session_is_required_and_reported_host_is_checked(self):
        self.assertEqual(self.client.get("/api/tasks").status_code, 403)
        self.assertEqual(self.client.post("/api/tasks", json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/tasks", headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get("/", headers={"Host": "attacker.invalid"}).status_code, 400)

    def test_home_has_four_workspaces_and_local_assets(self):
        text = self.client.get("/").text
        for name in ("audits", "libraries", "search", "environment", "sbom"):
            self.assertIn(f'id="page-{name}"', text)
        self.assertIn('data-page="environment"', text)
        for control in ("environment-status", "environment-filter", "environment-type", "environment-rows", "environment-package-filter", "environment-package-rows"):
            self.assertIn(f'id="{control}"', text)
        self.assertIn('Libraries / modules', text)
        self.assertIn('id="environment-package-dialog"', text)
        self.assertIn('aria-label="Filter packages or versions"', text)
        self.assertIn('placeholder="Browser | JSON"', text)
        self.assertIn('id="download-log"', text)
        self.assertIn('id="download-libdoc"', text)
        self.assertIn('id="interpreter-select"', text)
        self.assertIn('id="interpreter-dialog"', text)
        self.assertIn('id="open-libdoc"', text)
        self.assertIn('title="Download raw Robocop log"', text)
        self.assertNotIn('data-output="robocop"', text)
        self.assertNotIn('id="robocop-panel"', text)
        self.assertIn('id="member-title">Keywords</span>', text)
        self.assertIn('placeholder="Filter keywords..."', text)
        self.assertNotIn('placeholder="Filter members..."', text)
        script = self.client.get("/static/app.js").text
        self.assertIn('dialog.showModal()', script)
        self.assertNotIn("robocop-panel", script)
        self.assertNotIn("source.className='doc-source'", script)
        self.assertIn("python?'Modules':'Keywords'", script)
        self.assertIn("python?'Filter modules...':'Filter keywords...'", script)
        self.assertIn("byId('library-language').addEventListener('change',()=>{byId('library-name').value='';updateMemberLabels();})", script)
        for asset in ("app.css", "app.js", "htmx.min.js", "lucide.min.js"):
            self.assertEqual(self.client.get("/static/" + asset).status_code, 200)

    def test_environment_package_details_include_metadata(self):
        response = self.client.get("/api/environment/packages/robotframework", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        details = response.json()
        self.assertTrue(details["name"])
        self.assertTrue(details["version"])
        self.assertTrue(details["location"])
        self.assertIn("modules", details)
        self.assertIn("requires", details)
        self.assertIn("required_by", details)
        self.assertEqual(self.client.get("/api/environment/packages/no-such-package", headers=self.headers).status_code, 404)

    def test_environment_cache_is_in_memory_and_active_scans_are_reused(self):
        cache_url = "/api/environment/cache"
        self.assertEqual(self.client.get(cache_url, headers=self.headers).json(), {"data": None, "task": None})
        with patch.object(self.app.state.jobs.executor, "submit"):
            first = self.client.post("/api/tasks", headers=self.headers, json={"kind": "environment"}).json()
            second = self.client.post("/api/tasks", headers=self.headers, json={"kind": "environment"}).json()
        self.assertEqual(first["id"], second["id"])

        cached_data = {"python_version": "3.13", "packages": []}
        def complete_environment_worker(command, **kwargs):
            result = {"ok": True, "data": cached_data}
            (Path(command[-1]) / "result.json").write_text(json.dumps(result), encoding="utf-8")
            return SimpleNamespace(wait=lambda timeout: 0)

        with patch("rf_explorer.web.app.subprocess.Popen", side_effect=complete_environment_worker):
            self.app.state.jobs._run(first["id"])
        self.assertEqual(self.client.get(cache_url, headers=self.headers).json()["data"], cached_data)

        restarted_app = create_app(self.root / "jobs")
        self.addCleanup(restarted_app.state.jobs.close)
        self.assertEqual(restarted_app.state.jobs.environment_cache, {})

    def test_target_interpreter_runs_worker_and_has_its_own_cache(self):
        venv = self.root / "venv"
        (venv / "Scripts").mkdir(parents=True)
        (venv / "Scripts" / "python.exe").write_bytes(b"")
        (venv / "bin").mkdir()
        (venv / "bin" / "python").write_bytes(b"")
        python = str(next(path for path in ((venv / "Scripts" / "python.exe"), (venv / "bin" / "python"))).resolve())
        for kind, extra in (("library", {"name": "String", "language": "robot"}), ("search", {"pattern": "x"}), ("environment", {})):
            response = self.client.post("/api/tasks", headers=self.headers, json={"kind": kind, "target": str(self.project), **extra})
            self.assertEqual(response.status_code, 400, response.text)
        with patch.object(self.app.state.jobs.executor, "submit"):
            target = self.client.post("/api/tasks", headers=self.headers, json={"kind": "environment", "target": str(venv)}).json()
            server = self.client.post("/api/tasks", headers=self.headers, json={"kind": "environment", "target": sys.executable}).json()
        self.assertNotEqual(target["id"], server["id"])
        self.assertEqual(target["target"], python)
        self.assertEqual(server["target"], "")

        calls = []
        def complete_environment_worker(command, **kwargs):
            calls.append((command, kwargs["env"]))
            (Path(command[-1]) / "result.json").write_text(json.dumps({"ok": True, "data": {"python_version": "3.15"}}), encoding="utf-8")
            return SimpleNamespace(wait=lambda timeout: 0)

        with patch("rf_explorer.web.app.subprocess.Popen", side_effect=complete_environment_worker):
            self.app.state.jobs._run(target["id"])
        self.assertEqual(calls[0][0][0], python)
        self.assertIn("RF_EXPLORER_SUPPORT_PATH", calls[0][1])
        cache = self.client.get("/api/environment/cache", params={"target": python}, headers=self.headers).json()
        self.assertEqual(cache["data"], {"python_version": "3.15"})
        self.assertIsNone(self.client.get("/api/environment/cache", headers=self.headers).json()["data"])

    def test_interpreter_endpoints(self):
        detected = [{"path": sys.executable, "name": "base", "kind": "server", "server": True,
                     "python_version": "3.12", "robot_version": "7.4"}]
        with patch("rf_explorer.web.interpreters.detect", return_value=detected) as detect:
            response = self.client.get("/api/interpreters", params={"refresh": "true"}, headers=self.headers)
        self.assertEqual(response.json(), {"interpreters": detected})
        detect.assert_called_once_with(True)
        self.assertEqual(self.client.get("/api/interpreters/inspect", params={"path": str(self.project)}, headers=self.headers).status_code, 400)
        server = self.client.get("/api/interpreters/inspect", params={"path": sys.executable}, headers=self.headers).json()
        self.assertTrue(server["server"])
        self.assertTrue(server["python_version"])

    def test_audit_runs_in_worker_and_artifacts_are_downloadable(self):
        before = sorted(path.name for path in self.project.iterdir())
        identity = self.submit_without_queue({
            "kind": "audit", "path": str(self.project), "options": ["tests", "variables"],
            "robocop": True,
        })
        self.app.state.jobs._run(identity)
        response = self.client.get("/api/tasks/" + identity, headers=self.headers)
        task = response.json()
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual(task["data"]["summary"]["tests"], 1)
        self.assertEqual(sorted(path.name for path in self.project.iterdir()), before)
        for name in ("source", "temporary"):
            self.assertFalse((self.app.state.jobs.root / identity / name).exists())
        report = self.client.get(f"/artifacts/{identity}/report.html")
        self.assertEqual(report.status_code, 200)
        self.assertIn("sandbox allow-scripts", report.headers["content-security-policy"])
        self.assertIn("frame-src data: blob: 'self'", report.headers["content-security-policy"])
        self.assertNotIn("'unsafe-eval'", report.headers["content-security-policy"])
        self.assertIn('"robot_preview_url": "/robot-preview"', report.text)
        self.assertIn('id="repo-vscode" hidden', report.text)
        diagnostics = Path(task["data"]["vscode_diagnostics"])
        self.assertEqual(diagnostics, self.app.state.jobs.root / identity / "robocop.json")
        imported = json.loads(diagnostics.read_text(encoding="utf-8"))
        self.assertEqual(imported["project"], str(self.project.resolve()))
        self.assertEqual(imported["status"], task["data"]["robocop_status"])
        self.assertEqual(len(imported["findings"]), task["data"]["findings"])
        self.assertIn("Robot Framework", report.text)
        log = self.client.get(f"/artifacts/{identity}/robocop.log?download=true")
        self.assertEqual(log.status_code, 200)
        self.assertIn("attachment", log.headers["content-disposition"])
        self.assertEqual(self.client.get(f"/artifacts/{identity}/request.json").status_code, 404)
        self.assertEqual(self.client.get("/api/history", headers=self.headers).status_code, 200)

    def test_robot_preview_allows_templates_only_in_a_sandbox(self):
        response = self.client.get("/robot-preview")
        self.assertEqual(response.status_code, 200)
        policy = response.headers["content-security-policy"]
        self.assertIn("sandbox allow-scripts", policy)
        self.assertIn("default-src 'none'", policy)
        self.assertIn("script-src 'unsafe-inline' 'unsafe-eval'", policy)
        self.assertNotIn("allow-same-origin", policy)

    def test_library_runs_in_isolated_worker(self):
        identity = self.submit_without_queue({"kind": "library", "language": "python", "name": "os"})
        self.app.state.jobs._run(identity)
        task = self.client.get("/api/tasks/" + identity, headers=self.headers).json()
        self.assertEqual(task["status"], "completed", task)
        self.assertTrue(any(item["name"] == "getcwd" for item in task["data"]["entries"]))
        self.assertIn("OS routines", task["data"]["doc"])

    def test_robot_library_libdoc_is_downloadable(self):
        identity = self.submit_without_queue({"kind": "library", "language": "robot", "name": "BuiltIn"})
        self.app.state.jobs._run(identity)
        task = self.client.get("/api/tasks/" + identity, headers=self.headers).json()
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual(task["data"]["libdoc_artifact"], "library-libdoc.html")
        self.assertEqual(task["data"]["libdoc_filename"], "BuiltIn.html")
        response = self.client.get(f"/artifacts/{identity}/library-libdoc.html?download=true")
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response.headers["content-disposition"])
        self.assertIn('filename="BuiltIn.html"', response.headers["content-disposition"])
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("Should Be Equal", response.text)
        self.assertIn("<p>An always available standard library", response.text)
        preview = self.client.get(f"/artifacts/{identity}/library-libdoc.html")
        self.assertEqual(preview.status_code, 200)
        self.assertIn("inline", preview.headers["content-disposition"])
        self.assertIn("'unsafe-eval'", preview.headers["content-security-policy"])
        self.assertEqual(self.client.get(f"/artifacts/{identity}/library-libdoc.json").status_code, 404)

    def test_cancel_queued_task_and_invalid_git_input(self):
        identity = self.submit_without_queue({"kind": "library", "language": "robot", "name": "BuiltIn"})
        response = self.client.post(f"/api/tasks/{identity}/cancel", headers=self.headers)
        self.assertEqual(response.json()["status"], "cancelled")
        self.app.state.jobs._run(identity)
        self.assertFalse((self.app.state.jobs.root / identity / "result.json").exists())
        for url in ("file:///tmp/repo", "https://user:secret@example.org/repo", "--upload-pack=bad"):
            response = self.client.post("/api/tasks", headers=self.headers, json={"kind": "audit", "source": "git", "url": url})
            self.assertEqual(response.status_code, 400)

    def test_delete_completed_audit_and_reject_active_audit(self):
        identity = self.submit_without_queue({"kind": "audit", "path": str(self.project), "options": ["tests"]})
        response = self.client.delete(f"/api/tasks/{identity}", headers=self.headers)
        self.assertEqual(response.status_code, 409)

        self.app.state.jobs.items[identity]["status"] = "completed"
        audit_directory = self.app.state.jobs.root / identity
        (audit_directory / "report.html").write_text("report", encoding="utf-8")
        response = self.client.delete(f"/api/tasks/{identity}", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(audit_directory.exists())
        self.assertEqual(self.client.get(f"/api/tasks/{identity}", headers=self.headers).status_code, 404)
        self.assertNotIn(identity, self.client.get("/api/history", headers=self.headers).text)

    def test_sbom_history_lists_and_deletes_completed_sbom(self):
        identity = self.submit_without_queue({"kind": "sbom", "target": "", "library": "requests", "vulnerabilities": False})
        history = self.client.get("/api/history", headers=self.headers).text
        self.assertIn(identity, history)
        self.assertIn("SBOM", history)
        response = self.client.delete(f"/api/tasks/{identity}", headers=self.headers)
        self.assertEqual(response.status_code, 409)

        self.app.state.jobs.items[identity]["status"] = "completed"
        sbom_directory = self.app.state.jobs.root / identity
        (sbom_directory / "sbom-report.html").write_text("report", encoding="utf-8")
        response = self.client.delete(f"/api/tasks/{identity}", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(sbom_directory.exists())
        self.assertNotIn(identity, self.client.get("/api/history", headers=self.headers).text)

    def test_directory_browser_lists_directories_not_files(self):
        child = self.project / "scenarios"
        child.mkdir()
        response = self.client.get("/api/directories", params={"path": str(self.project)}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["children"], ["scenarios"])
        self.assertEqual(response.json()["child_paths"], [str(child.resolve())])

    def test_sbom_page_and_report_downloads(self):
        from rf_explorer.sbom.reports import write_reports
        text = self.client.get("/").text
        self.assertIn("SBOM &amp; Vulnerability", text)
        for control in ("sbom-form", "sbom-target", "sbom-library", "sbom-audit", "sbom-excel", "sbom-json", "sbom-html"):
            self.assertIn(f'id="{control}"', text)
        identity = self.submit_without_queue({"kind": "sbom", "target": "", "library": "requests", "vulnerabilities": False})
        self.assertEqual(self.app.state.jobs.items[identity]["label"], "requests")
        bom = {"bomFormat": "CycloneDX", "specVersion": "1.6", "components": [
            {"bom-ref": "dep", "name": "dep", "version": "1", "type": "library"}], "dependencies": []}
        write_reports(bom, None, self.app.state.jobs.root / identity, ["html", "excel", "json"])
        excel = self.client.get(f"/artifacts/{identity}/sbom-report.xlsx?download=true")
        self.assertEqual(excel.status_code, 200)
        self.assertIn("spreadsheetml", excel.headers["content-type"])
        self.assertIn("attachment", excel.headers["content-disposition"])
        report = self.client.get(f"/artifacts/{identity}/sbom-report.html")
        self.assertIn("sandbox allow-scripts", report.headers["content-security-policy"])
        self.assertIn("Software Bill of Materials", report.text)
        self.assertEqual(self.client.get(f"/artifacts/{identity}/sbom.cdx.json").json()["bomFormat"], "CycloneDX")


class WebWorkerTests(unittest.TestCase):
    def test_environment_reuses_cli_scan_cache_and_preserves_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            with patch.object(scanner, "CACHE_DIR", cache), \
                    patch.object(scanner, "CACHE_PATH", cache / "scan.json"), \
                    patch.object(scanner, "_distribution_fingerprint", return_value="environment"), \
                    patch.object(scanner, "_installed_packages_snapshot", return_value=(1, "packages")), \
                    patch.object(scanner, "_discover_modules", return_value=["BuiltIn", "example_module"]), \
                    patch.object(scanner, "probe_robot_keywords", return_value=(True, 123)) as probe, \
                    patch.object(scanner, "probe_python_functions", return_value=17), \
                    patch("rf_explorer.web.worker.importlib.metadata.distributions", return_value=[]), \
                    patch("rf_explorer.web.worker.importlib.metadata.version", return_value="7.0"), \
                    patch.object(scanner, "console"):
                first = _environment()
                second = _environment()
            probe.assert_called_once_with("BuiltIn")
            self.assertEqual(first, second)
            self.assertEqual(second["robot"], [("BuiltIn", 123)])
            self.assertEqual(second["python"], [("example_module", 17)])
            self.assertEqual(second["robot_version"], "7.0")
            self.assertIn("Collections", second["standard_libraries"])
            self.assertNotIn("Collections", [name for name, _ in second["robot"]])
            self.assertTrue((cache / "scan.json").is_file())

    def test_sbom_worker_writes_reports_and_security_summary(self):
        from rf_explorer.sbom.impact import analyze_impact

        bom = {"bomFormat": "CycloneDX", "specVersion": "1.6",
               "metadata": {"component": {"bom-ref": "environment", "name": "robot75", "type": "application"}},
               "components": [{"bom-ref": "dep", "name": "dep", "version": "2", "type": "library", "purl": "pkg:pypi/dep@2"},
                              {"bom-ref": "safe", "name": "safe", "version": "1", "type": "library", "purl": "pkg:pypi/safe@1"}],
               "dependencies": [{"ref": "environment", "dependsOn": ["dep", "safe"]}]}
        audit = {"dependencies": [{"name": "dep", "version": "2", "vulns": [{"id": "CVE-1"}, {"id": "CVE-1"}, {"id": "CVE-2"}]},
                                  {"name": "safe", "version": "1", "vulns": []}],
                 "metadata": {"service": "PyPI", "tool_version": "test", "completed_at": "test"}}
        with tempfile.TemporaryDirectory() as directory, \
                patch("rf_explorer.sbom.core.collect", return_value=bom) as collect, \
                patch("rf_explorer.sbom.core.audit_bom", return_value=audit), \
                patch("rf_explorer.sbom.impact.analyze_impact", wraps=analyze_impact) as impact:
            data = _sbom({"kind": "sbom", "target": "", "library": "", "vulnerabilities": True}, Path(directory))
            self.assertTrue((Path(directory) / "sbom-report.xlsx").is_file())
            html = (Path(directory) / "sbom-report.html").read_text(encoding="utf-8")
        self.assertIn('id="impact-rows"', html)
        self.assertIn("No fix listed", html)
        self.assertNotIn("Impact analysis not performed", html)
        impact.assert_called_once_with(audit, collect.call_args.args[0], 900)
        self.assertIsNone(collect.call_args.args[1])
        self.assertEqual(data["components"], 2)
        self.assertEqual(data["relationships"], 2)
        self.assertEqual((data["affected"], data["advisories"]), (1, 2))
        self.assertEqual(set(data["artifacts"]), {"sbom-report.html", "sbom-report.xlsx", "sbom.cdx.json", "vulnerabilities.json"})

    def test_sbom_rejects_non_python_target(self):
        with tempfile.TemporaryDirectory() as directory:
            tool = Path(directory) / "tool.exe"
            tool.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Python interpreter"):
                _sbom({"kind": "sbom", "target": str(tool)}, Path(directory))

    def test_git_urls_require_explicit_safe_protocol(self):
        self.assertEqual(validate_git_url("ssh://git@gitlab.com/team/project.git"), "ssh://git@gitlab.com/team/project.git")
        self.assertEqual(validate_git_url("https://github.com/team/project.git"), "https://github.com/team/project.git")
        for value in ("file:///project", "git://github.com/team/project", "https://user:token@github.com/team/project", "https://github.com/team/project?token=secret"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_git_url(value)

    def test_git_audit_keeps_report_but_removes_clone(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = root / "fixture"
            fixture.mkdir()
            (fixture / "suite.robot").write_text("*** Test Cases ***\nExample\n    No Operation\n", encoding="utf-8")
            job = root / "job"
            job.mkdir()

            def clone(command, **kwargs):
                self.assertEqual(command[0], "git")
                self.assertIn("--depth", command)
                self.assertEqual(command[command.index("--branch") + 1], "main")
                shutil.copytree(fixture, job / "source")
                return SimpleNamespace(returncode=0, stderr="")

            with patch("rf_explorer.web.worker.subprocess.run", side_effect=clone):
                result = _audit({"source": "git", "url": "https://github.com/example/project.git", "branch": "main",
                                 "options": ["tests"], "robocop": False}, job)
            self.assertEqual(result["summary"]["tests"], 1)
            self.assertTrue((job / "report.html").is_file())
            self.assertTrue((job / "robocop.log").is_file())
            self.assertFalse((job / "source").exists())

    def test_robot_library_and_keyword_search_reuse_core(self):
        library = _library({"language": "robot", "name": "BuiltIn"})
        self.assertIsNone(library["libdoc_artifact"])
        self.assertFalse((Path.cwd() / "library-libdoc.html").exists())
        self.assertTrue(any(item["name"] == "Should Be Equal" for item in library["entries"]))
        self.assertTrue(library["doc_html"])
        self.assertTrue(all("doc_html" in item for item in library["entries"]))
        call_method = next(item for item in library["entries"] if item["name"] == "Call Method")
        self.assertIn("<table>", call_method["doc_html"])
        self.assertIn("escaped\\=equals", call_method["doc_html"])
        with patch("rf_explorer.scanner.scan_modules", return_value={"robot": [("BuiltIn", 1)]}):
            result = _search({"pattern": "^Should Be Equal$"})
        self.assertEqual(result["total"], 1)
        self.assertTrue(result["entries"][0]["doc"])
        self.assertTrue(result["entries"][0]["doc_html"])

    def test_keyword_search_includes_standard_libraries_missing_from_the_package_scan(self):
        with patch("rf_explorer.scanner.scan_modules", return_value={"robot": []}):
            result = _search({"pattern": "^Append To List$"})
        self.assertEqual([(item["name"], item["library"]) for item in result["entries"]], [("Append To List", "Collections")])

    def test_robot_documentation_renders_tables_and_preserves_xml(self):
        source = (
            "Add a tag in the opened XML.\n\nParameters:\n"
            "| Name | Description |\n| balise | Tag name |\n"
            "| xpath | Parent selector |\n\nExample:\n"
            "| Load XML | people.xml |\n| Add tag | birthday | 24/01/1948 |\n\n"
            "| <PersonneType>\n|   <nom> Descartes </nom>\n| </PersonneType>\n"
        )
        rendered = _robot_doc_html(source)
        self.assertEqual(rendered.count("<table>"), 2)
        self.assertIn("<pre>", rendered)
        self.assertIn("&lt;PersonneType&gt;", rendered)
        self.assertIn("&lt;nom&gt; Descartes &lt;/nom&gt;", rendered)
        self.assertNotIn("<PersonneType>", rendered)

    def test_robot_documentation_rejects_executable_html_and_unsafe_links(self):
        rendered = _robot_doc_html(
            '<script>alert(1)</script>\n<img src=x onerror=alert(1)>\n\n'
            '[javascript:alert(1)|Unsafe]\n[https://example.test/docs|Documentation]'
        )
        self.assertNotIn("<script", rendered)
        self.assertNotIn("<img", rendered)
        self.assertNotIn('href="javascript:', rendered)
        self.assertIn('href="https://example.test/docs"', rendered)

    def test_python_documentation_keeps_existing_plain_text_contract(self):
        library = _library({"language": "python", "name": "os"})
        self.assertEqual(library["scope"], "Python")
        self.assertNotIn("doc_html", library)
        self.assertTrue(any(item["name"] == "getcwd" and item["doc"] for item in library["entries"]))


if __name__ == "__main__":
    unittest.main()