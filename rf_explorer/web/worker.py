"""Run one web task in an isolated Python process."""

import base64
import importlib
import importlib.metadata
import inspect
import io
import json
import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

# Import paths of the target interpreter when the task runs outside the server environment.
TARGET_PATHS = None


def use_target_environment(directory, support):
    """Keep the target's packages first and borrow RF Explorer dependencies from the server."""
    global TARGET_PATHS
    borrowed = [path for path in support.split(os.pathsep) if path]
    excluded = {os.path.normcase(os.path.realpath(path))
                for path in (str(directory), str(Path(__file__).resolve().parents[2]), *borrowed)}
    TARGET_PATHS = [path for path in sys.path if path and os.path.normcase(os.path.realpath(path)) not in excluded]
    sys.path.extend(path for path in borrowed if path not in sys.path)
    from rf_explorer import scanner
    scanner.MODULE_PATHS = TARGET_PATHS


def _target_robot_version():
    distribution = next(iter(importlib.metadata.distributions(name="robotframework", path=TARGET_PATHS)), None)
    return distribution.version if distribution else None


def _require_target_robot():
    if TARGET_PATHS is not None and not _target_robot_version():
        raise ValueError("Robot Framework is not installed in " + sys.executable)


def cleanup_task_sources(directory):
    def writable_remove(function, path, error):
        os.chmod(path, 0o700)
        function(path)
    for name in ("source", "temporary"):
        path = directory / name
        if path.exists():
            shutil.rmtree(path, onerror=writable_remove)


def validate_git_url(value):
    parsed = urlsplit(value)
    if parsed.scheme not in ("https", "ssh") or not parsed.hostname or parsed.password:
        raise ValueError("Use an HTTPS or SSH Git URL, without a password or token.")
    if parsed.scheme == "https" and parsed.username:
        raise ValueError("Use credentials configured in Git, not in the URL.")
    if parsed.query or parsed.fragment or any(character.isspace() for character in value):
        raise ValueError("The Git URL must not contain whitespace, query parameters or fragments.")
    return value


def _log(message):
    print(message, flush=True)


def _git_auth_environment(payload):
    # Sent as an HTTP header through the environment, so the secret never appears in the command line or the URL.
    secret = payload.get("git_secret", "")
    if not secret:
        return {}
    user = payload.get("git_username", "").strip() or "x-access-token"
    if ":" in user:
        raise ValueError("The Git username must not contain ':'.")
    token = base64.b64encode(f"{user}:{secret}".encode("utf-8")).decode("ascii")
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {token}"}


def _audit(payload, directory):
    from rf_explorer.audit.analysis import collect_robocop, write_robocop_report
    from rf_explorer.audit.core import AuditResult, Collector
    from rf_explorer.audit.exporters import export_html, export_json
    from rf_explorer.audit.scanner import ExecutionScanner, MarkdownScanner, PythonKeywordScanner, RobotScanner, VariableScanner

    clone = directory / "source"
    try:
        if payload.get("source") == "git":
            url = validate_git_url(payload.get("url", ""))
            branch = payload.get("branch", "").strip()
            if branch.startswith("-") or any(character.isspace() for character in branch):
                raise ValueError("Invalid branch name.")
            command = ["git", "-c", "core.hooksPath=" + str(directory / "disabled-hooks"),
                       "-c", "protocol.file.allow=never", "clone", "--depth", "1", "--single-branch"]
            if branch:
                command.extend(["--branch", branch])
            command.extend(["--", url, "source"])
            _log("Cloning " + url)
            environment = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
            environment.update(_git_auth_environment(payload))
            process = subprocess.run(command, capture_output=True, text=True, timeout=300, env=environment, cwd=str(directory))
            if process.returncode:
                details = "\n".join(line.strip() for line in process.stderr.splitlines() if line.strip())[-3000:]
                raise ValueError("Git clone failed. Check the URL and locally configured Git access.\n" + details)
            project = clone
        else:
            project = Path(payload.get("path", "")).expanduser().resolve()
            if not payload.get("path") or not project.is_dir():
                raise ValueError("Choose an existing local project directory.")
        if directory == project or project in directory.parents:
            raise ValueError("Application artifacts must be outside the audited project.")

        options = set(payload.get("options", []))
        scanners = []
        if "tests" in options:
            scanners.append(RobotScanner(keyword_mode="user"))
        if "keywords" in options:
            scanners.append(PythonKeywordScanner())
        if "technical_keywords" in options:
            scanners.append(RobotScanner(keyword_mode="technical", library_filter=payload.get("library") or None, collect_project=False))
        if "variables" in options:
            scanners.append(VariableScanner())
        if "docs" in options:
            scanners.append(MarkdownScanner())
        if "executions" in options:
            scanners.append(ExecutionScanner())
        if not scanners:
            raise ValueError("Select at least one audit scope.")

        config = None
        if payload.get("config_text"):
            config = directory / "robocop.toml"
            config.write_text(payload["config_text"], encoding="utf-8")
        elif payload.get("config_path"):
            config = Path(payload["config_path"]).expanduser()
            if not config.is_absolute():
                config = project / config
            if not config.is_file():
                raise ValueError("The selected Robocop configuration does not exist.")

        result = AuditResult()
        _log("Scanning " + str(project) + " (" + ", ".join(type(item).__name__ for item in scanners) + ")")
        Collector(scanners).run(str(project), result)
        _log("Found " + str(len(result.libraries)) + " libraries and " + str(len(result.resources)) + " resources")
        _log("Running Robocop" if payload.get("robocop", True) else "Robocop disabled")
        lint = collect_robocop(str(project), enabled=payload.get("robocop", True),
                              config=str(config) if config else None, log_path=directory / "robocop.log")
        _log("Robocop status: " + str(lint["status"]) + ", findings: " + str(len(lint.get("findings", []))))
        if not (directory / "robocop.log").exists():
            (directory / "robocop.log").write_text(lint.get("message") or lint["status"], encoding="utf-8")
        _log("Writing report")
        export_html(result, str(directory / "report.html"), scanned_path=str(project),
                    language=payload.get("language", "en"), embed_artifacts=payload.get("embed_artifacts", False),
                    analysis=lint, robot_preview_url="/robot-preview")
        export_json(result, str(directory / "audit.json"), scanned_path=str(project))
        vscode_diagnostics = None
        if payload.get("source") != "git":
            diagnostics = (directory / "robocop.json").resolve()
            write_robocop_report(diagnostics, project, lint, config)
            vscode_diagnostics = str(diagnostics)
        _log("Audit completed")
        return {"summary": result.summary, "libraries": len(result.libraries), "resources": len(result.resources),
                "robocop_status": lint["status"], "robocop_message": lint.get("message", ""),
                "vscode_diagnostics": vscode_diagnostics,
                "findings": len(lint.get("findings", [])), "project": payload.get("url") if payload.get("source") == "git" else str(project),
                "artifacts": ["report.html", "audit.json", "robocop.log", "worker.log"]}
    finally:
        if clone.exists():
            cleanup_task_sources(directory)


def _operating_system() -> str:
    system = platform.system()
    if system == "Linux":
        for filename in ("/etc/os-release", "/usr/lib/os-release"):
            try:
                release = Path(filename).read_text(encoding="utf-8")
            except FileNotFoundError:
                continue
            for line in release.splitlines():
                if line.startswith("PRETTY_NAME="):
                    name = " ".join(shlex.split(line.partition("=")[2]))
                    if name:
                        return name
            break
    if system == "Darwin":
        return f"macOS {platform.mac_ver()[0]}".strip()
    return f"{system} {platform.release()}".strip()


def _environment():
    from rf_explorer.scanner import scan_modules
    scan = scan_modules(use_cache=True)
    distributions = (importlib.metadata.distributions(path=TARGET_PATHS) if TARGET_PATHS is not None
                     else importlib.metadata.distributions())
    packages = sorted(
        [{"name": item.metadata.get("Name", ""), "version": item.version} for item in distributions],
        key=lambda item: item["name"].casefold(),
    )
    robot_version = _target_robot_version() if TARGET_PATHS is not None else importlib.metadata.version("robotframework")
    try:
        from robot.libraries import STDLIBS
        standard_libraries = sorted(STDLIBS)
    except ImportError:
        standard_libraries = []
    return {"robot": scan["robot"], "python": scan["python"], "packages": packages, "standard_libraries": standard_libraries,
            "interpreter": sys.executable, "python_version": sys.version.split()[0],
            "robot_version": robot_version, "operating_system": _operating_system(),
            "architecture": platform.machine(), "hostname": socket.gethostname()}


def _robot_doc_html(text):
    import bleach
    from robot.utils.htmlformatters import HtmlFormatter

    return bleach.clean(
        HtmlFormatter().format(escape(text or "")),
        tags={"p", "br", "pre", "code", "table", "thead", "tbody", "tr", "th", "td",
              "b", "strong", "i", "em", "u", "h1", "h2", "h3", "h4", "h5", "h6",
              "ul", "ol", "li", "hr", "a"},
        attributes={"a": ["href", "title"]},
        protocols={"http", "https", "mailto"},
        strip=True,
    )


def _library(payload, directory=None):
    from rf_explorer.core import _normalize_libdoc_input, list_python_functions, list_robot_keywords
    from rf_explorer.scanner import suppress_output
    from rf_explorer.utils import load_robot_library_doc
    name = payload["name"].strip()
    if payload.get("language") == "python":
        with suppress_output():
            module = importlib.import_module(name)
            values = list_python_functions(name) or []
        entries = []
        for label, value in values:
            try:
                signature = str(inspect.signature(value))
            except (TypeError, ValueError):
                signature = ""
            entries.append({"name": label, "args": [signature] if signature else [], "doc": inspect.getdoc(value) or ""})
        return {"name": module.__name__, "doc": inspect.getdoc(module) or "", "entries": entries,
                "version": str(getattr(module, "__version__", "")), "scope": "Python"}
    _require_target_robot()
    with suppress_output():
        values = list_robot_keywords(name, quiet=True)
        doc, resolved = load_robot_library_doc(_normalize_libdoc_input(name))
    if values is None or doc is None:
        raise ValueError("This Robot library could not be loaded in the active environment.")
    library_doc, version, scope = doc.doc, doc.version, doc.scope
    artifact = None
    if directory is not None:
        from robot.libdocpkg.htmlwriter import LibdocHtmlWriter
        # The libdoc CLI converts Robot doc syntax (tables, *bold*, links) before writing HTML.
        doc.convert_docs_to_html()
        output = io.StringIO()
        LibdocHtmlWriter().write(doc, output)
        artifact = "library-libdoc.html"
        (Path(directory) / artifact).write_text(output.getvalue(), encoding="utf-8")
    filename = re.sub(r"[^A-Za-z0-9._-]+", "_", resolved.split("::", 1)[0]).strip("._") or "library"
    locations = {item.name: (getattr(item, "source", None), getattr(item, "lineno", None)) for item in doc.keywords}

    def location(source, line):
        return {"source": str(source), "line": line} if source and os.path.isfile(str(source)) else {}

    return {"name": resolved, "doc": library_doc, "doc_html": _robot_doc_html(library_doc), "version": version, "scope": scope,
            "libdoc_artifact": artifact,
            "libdoc_filename": filename + ".html",
            **location(getattr(doc, "source", None), getattr(doc, "lineno", None)),
            "entries": [{"name": item["name"], "args": [str(arg) for arg in item["args"]], "doc": item.get("doc", ""),
                         "doc_html": _robot_doc_html(item.get("doc", "")),
                         **location(*locations.get(item["name"], (None, None)))} for item in values]}


def _search(payload):
    from rf_explorer.core import _load_robot_keywords_with_cache
    from rf_explorer.scanner import scan_modules
    from robot.libraries import STDLIBS
    _require_target_robot()
    pattern = re.compile(payload["pattern"], re.IGNORECASE)
    matches = []
    skipped = []
    # Standard libraries ship with Robot Framework, so the package scan does not list them.
    names = sorted({name for name, _ in scan_modules()["robot"]} | set(STDLIBS), key=str.casefold)
    for name in names:
        try:
            values = _load_robot_keywords_with_cache(name, suppress_errors=True) or []
        except Exception:
            skipped.append(name)
            continue
        for item in values:
            if pattern.search(item["name"]):
                matches.append({"name": item["name"], "library": item.get("library") or name,
                                "args": [str(arg) for arg in item["args"]], "doc": item.get("doc", ""),
                                "doc_html": _robot_doc_html(item.get("doc", ""))})
    return {"entries": matches[:2000], "total": len(matches), "truncated": len(matches) > 2000, "skipped": skipped}


def _sbom(payload, directory):
    try:
        from rf_explorer.sbom.core import ReportError, audit_bom, collect, resolve_python
        from rf_explorer.sbom.impact import analyze_impact
        from rf_explorer.sbom.reports import write_reports
    except ImportError as error:
        raise ValueError("SBOM dependencies are missing. Run: python -m pip install lib-explorer") from error
    target = payload.get("target", "").strip() or None
    library = payload.get("library", "").strip() or None
    try:
        python = resolve_python(target)
        # The interpreter is executed by CycloneDX, so only accept Python executables.
        if not python.name.casefold().startswith("python"):
            raise ValueError("Choose a virtual environment folder or a Python interpreter.")
        _log("Collecting CycloneDX inventory from " + str(python) + (" for " + library if library else ""))
        bom = collect(python, library, None, 900)
        components = bom.get("components", [])
        _log("Found " + str(len(components)) + " components")
        findings = None
        impact = None
        if payload.get("vulnerabilities"):
            _log("Querying PyPI advisories with pip-audit (package names and versions only)")
            findings = audit_bom(bom, 900)
            _log("Checking remediation impact without installing packages")
            impact = analyze_impact(findings, python, 900)
        _log("Writing HTML, Excel and JSON reports")
        paths = write_reports(bom, findings, directory, ["html", "excel", "json"], impact=impact)
    except ReportError as error:
        raise ValueError(str(error)) from error
    entries = findings["dependencies"] if findings else []
    project = bom.get("metadata", {}).get("component", {})
    _log("SBOM completed")
    return {"project": f'{project.get("name", "Python environment")} {project.get("version", "")}'.strip(),
            "interpreter": str(python), "components": len(components),
            "relationships": sum(len(item.get("dependsOn", [])) for item in bom.get("dependencies", [])),
            "audited": findings is not None, "affected": sum(bool(entry.get("vulns")) for entry in entries),
            "advisories": sum(len({vuln["id"] for vuln in entry.get("vulns", [])}) for entry in entries),
            "artifacts": [path.name for path in paths]}


def main():
    directory = Path(sys.argv[1]).resolve()
    payload = json.loads((directory / "request.json").read_text(encoding="utf-8"))
    payload["git_secret"] = os.environ.pop("RF_EXPLORER_GIT_SECRET", "")
    temporary_directory = directory / "temporary"
    temporary_directory.mkdir(exist_ok=True)
    tempfile.tempdir = str(temporary_directory)
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = str(temporary_directory)
    try:
        if os.environ.get("RF_EXPLORER_SUPPORT_PATH"):
            use_target_environment(directory, os.environ["RF_EXPLORER_SUPPORT_PATH"])
        kind = payload["kind"]
        handlers = {"audit": lambda: _audit(payload, directory), "environment": _environment,
                    "library": lambda: _library(payload, directory), "search": lambda: _search(payload),
                    "sbom": lambda: _sbom(payload, directory)}
        result = {"ok": True, "data": handlers[kind]()}
    except Exception as error:
        result = {"ok": False, "error": str(error)}
    temporary = directory / "result.tmp"
    temporary.write_text(json.dumps(result, ensure_ascii=True, default=str), encoding="utf-8")
    temporary.replace(directory / "result.json")
    cleanup_task_sources(directory)


if __name__ == "__main__":
    main()