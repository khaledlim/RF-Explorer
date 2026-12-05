
import argparse
import os
import shlex
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from rich.console import Console
from rich.syntax import Syntax
from rf_explorer.audit.core import AuditResult, Collector
from rf_explorer.audit.scanner import ExecutionScanner, MarkdownScanner, RobotScanner, PythonKeywordScanner, VariableScanner
from rf_explorer.audit.exporters import export_json, export_html, export_excel
from rf_explorer.audit.exporters.i18n import DEFAULT_LANGUAGE, LANGUAGES
from rf_explorer.audit import __version__

def _bundled_robocop_config_path():
    source_tree_config = Path(__file__).resolve().parents[2] / "robocop.toml"
    installed_config = Path(sysconfig.get_path("data")) / "share" / "lib-explorer" / "robocop.toml"
    for candidate in (source_tree_config, installed_config):
        if candidate.is_file():
            return candidate
    return None


def _manage_default_robocop_config():
    from rf_explorer.audit.analysis import default_robocop_config_path

    config_path = default_robocop_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    if not config_path.is_file():
        template_path = _bundled_robocop_config_path()
        if template_path is None:
            print("No bundled Robocop config found; Robocop's built-in default rules will be used.")
            return 0
        shutil.copyfile(template_path, config_path)

    Console().print(f"[bold]Default Robocop config:[/bold] {config_path}")
    Console().print(Syntax(config_path.read_text(encoding="utf-8"), "toml", line_numbers=True))
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    try:
        if editor:
            editor_command = shlex.split(editor)
            executable = Path(editor_command[0]).name.casefold()
            if executable in ("code", "code.cmd", "code.exe") and "--wait" not in editor_command:
                editor_command.append("--wait")
            subprocess.run([*editor_command, str(config_path)], check=False)
        elif os.name == "nt":
            os.startfile(str(config_path))
        else:
            opener = shutil.which("open" if sys.platform == "darwin" else "xdg-open")
            if not opener:
                print("No editor found. Set VISUAL or EDITOR to edit the Robocop config.")
                return 2
            subprocess.Popen([opener, str(config_path)])
    except (OSError, ValueError) as error:
        print(f"Could not open Robocop config: {error}")
        return 2

    print(f"Default Robocop config: {config_path}")
    print("Save your changes and close the editor, then rerun the audit to apply them.")
    return 0


def build_parser(prog=None):
    parser = argparse.ArgumentParser(description="RF Audit Tool", prog=prog)
    parser.add_argument("--path", help="Path file or folder", required=False)
    parser.add_argument("--version", action="store_true")

    parser.add_argument("--all", action="store_true")
    parser.add_argument("--tests", action="store_true")
    parser.add_argument("--keywords", action="store_true")
    parser.add_argument("--technical-keywords", action="store_true", help="Analyze technical keywords used by tests")
    parser.add_argument("--keyword-mode", choices=("user", "technical", "both"), default="user", help="Compatibility mode for technical keyword analysis")
    parser.add_argument("--library", "-lib", dest="library", help="Filter technical keywords by library")
    parser.add_argument("--variables", action="store_true")
    parser.add_argument("--docs", action="store_true", help="Analyze Markdown files containing Robot tests")
    parser.add_argument(
        "--executions", "--execution",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Analyze Robot Framework output.xml reports (enabled by default)",
    )

    parser.add_argument("--export-json")
    parser.add_argument("--export-html")
    parser.add_argument("--no-robocop", action="store_true", help="Skip optional Robocop analysis in the HTML report")
    parser.add_argument("--config", "--robocop-config", dest="robocop_config", help="Robocop config file; relative paths are resolved from --path")
    parser.add_argument("--default-config", action="store_true", help="Display and edit RF Explorer's default Robocop config (independent of --path)")
    parser.add_argument("--embed-artifacts", action="store_true", help="Embed Robot log.html and report.html in the HTML report")
    parser.add_argument("--language", choices=LANGUAGES, default=DEFAULT_LANGUAGE, help="Default language of the HTML report")
    parser.add_argument("--export-excel")

    return parser


def execute_audit(args):
    if args.version:
        print(__version__)
        return 0

    if args.default_config:
        return _manage_default_robocop_config()

    if not args.path:
        print("Error: --path is required")
        return 2

    project_path = args.path or os.getcwd()
    if not os.path.exists(project_path):
        print("Error: path not found")
        return 2

    args.path = project_path

    if not any([args.all, args.tests, args.keywords, args.technical_keywords, args.variables, args.docs, args.executions]):
        print("No scan option provided")
        return 2

    if args.all:
        args.tests = args.keywords = args.variables = args.docs = args.executions = True

    result = AuditResult()

    scanners = []

    if args.tests:
        scanners.append(RobotScanner(keyword_mode="user"))

    technical_requested = (
        args.all or args.technical_keywords
        or args.keyword_mode in ("technical", "both")
    )
    if technical_requested:
        scanners.append(RobotScanner(keyword_mode="technical", library_filter=args.library, collect_project=False))

    if args.keywords:
        scanners.append(PythonKeywordScanner())

    if args.docs:
        scanners.append(MarkdownScanner())

    if args.executions:
        scanners.append(ExecutionScanner())

    if args.variables:
        scanners.append(VariableScanner())

    Collector(scanners).run(args.path, result)

    summary = result.summary.copy()
    libs = len(getattr(result, "libraries", []))
    ress = len(getattr(result, "resources", []))
    tags = getattr(result, "tags", {})

    ordered = {"libraries": libs, "resources": ress}
    ordered.update(summary)
    ordered["tags"] = len(tags)
    print("SUMMARY:", ordered)

    if args.export_json:
        export_json(result, args.export_json, scanned_path=args.path)

    if args.export_html:
        from rf_explorer.audit.analysis import collect_robocop
        robocop = collect_robocop(args.path, enabled=not args.no_robocop, config=args.robocop_config)
        export_html(
            result,
            args.export_html,
            scanned_path=args.path,
            language=args.language,
            embed_artifacts=args.embed_artifacts,
            analysis=robocop,
        )

    if args.export_excel:
        export_excel(result, args.export_excel, scanned_path=args.path)

    return 0


def run_cli(argv=None, prog=None):
    parser = build_parser(prog=prog)
    args = parser.parse_args(argv)
    return execute_audit(args)

def main():
    raise SystemExit(run_cli())

if __name__ == "__main__":
    main()
