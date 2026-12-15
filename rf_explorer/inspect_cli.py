"""JSON commands used by editor integrations (environment, libraries, keywords, SBOM, Robocop tools)."""
import argparse
import json
import sys
from pathlib import Path

from rf_explorer.target_env import adopt_target_packages, other_interpreter, run_in, without_target

FORMAT = "rf-explorer-inspect-v1"


def build_parser(prog="rf-explorer inspect"):
    parser = argparse.ArgumentParser(prog=prog, description="Write RF Explorer inspections as JSON.")
    commands = parser.add_subparsers(dest="kind", required=True)
    environment = commands.add_parser("environment", help="Interpreter, installed packages and Robot libraries")
    library = commands.add_parser("library", help="Robot library documentation")
    library.add_argument("--name", required=True)
    library.add_argument("--libdoc-dir", help="Also write the libdoc HTML page into this folder")
    search = commands.add_parser("search", help="Search keywords in installed Robot libraries")
    search.add_argument("--pattern", required=True)
    sbom = commands.add_parser("sbom", help="CycloneDX inventory of a Python environment")
    sbom.add_argument("--library", help="Limit the inventory to one library")
    sbom.add_argument("--vulnerabilities", action="store_true", help="Check advisories with pip-audit")
    sbom.add_argument("--output-dir", required=True, help="Folder receiving the reports")
    robocop = commands.add_parser("robocop", help="Apply Robocop safe fixes or formatting to a project")
    robocop.add_argument("--action", choices=("fix", "format"), required=True)
    robocop.add_argument("--path", required=True, help="Project directory")
    robocop.add_argument("--config", help="Robocop config file")
    package = commands.add_parser("package", help="Metadata of an installed Python package")
    package.add_argument("--name", required=True)
    config = commands.add_parser("config", help="Where Robocop's configuration files are")
    config.add_argument("--path", required=True, help="Project directory")
    config.add_argument("--create-global", action="store_true", help="Create the personal config from the bundled template")
    interpreters = commands.add_parser("interpreters", help="Python interpreters and virtual environments found on this machine")
    interpreters.add_argument("--refresh", action="store_true", help="Detect them again instead of using the cache")
    interpreter = commands.add_parser("interpreter", help="Validate and describe one interpreter or environment folder")
    interpreter.add_argument("--path", required=True)
    for command in (environment, library, search, sbom, package):
        command.add_argument("--target", help="Python interpreter or environment folder to inspect (default: this one)")
    for command in commands.choices.values():
        command.add_argument("--output", required=True, help="JSON result file")
    return parser


def _environment():
    from rf_explorer.web.worker import _environment as collect
    return collect()


def _other_interpreter(args):
    """Python executable of the requested target, or None when this interpreter is the target."""
    if args.kind not in ("environment", "library", "search", "package"):
        return None
    return other_interpreter(args.target)


def _delegate(args, python, argv):
    """Runs the same inspection with the target's own packages, as the web server does."""
    output = Path(args.output)
    output.unlink(missing_ok=True)
    process = run_in(python, "rf_explorer.inspect_cli", without_target(argv), capture_output=True, text=True)
    if not output.is_file():
        detail = (process.stderr or process.stdout).strip()[-500:]
        raise ValueError(f"The inspection could not run with {python}. {detail}".strip())
    return process.returncode


def _run(args):
    from rf_explorer.web import worker
    if args.kind == "interpreters":
        from rf_explorer.web.interpreters import detect
        return {"interpreters": detect(args.refresh)}
    if args.kind == "interpreter":
        from rf_explorer.web.interpreters import describe
        return describe(args.path)
    if args.kind == "environment":
        return _environment()
    if args.kind == "library":
        directory = None
        if args.libdoc_dir:
            directory = Path(args.libdoc_dir)
            directory.mkdir(parents=True, exist_ok=True)
        return worker._library({"name": args.name, "language": "robot"}, directory)
    if args.kind == "search":
        return worker._search({"pattern": args.pattern})
    if args.kind == "config":
        from rf_explorer.audit.analysis import robocop_config_info
        if not Path(args.path).is_dir():
            raise ValueError("The project directory was not found.")
        return robocop_config_info(args.path, args.create_global)
    if args.kind == "package":
        from rf_explorer.web.interpreters import package_details, resolve_interpreter
        python = resolve_interpreter(args.target) if args.target else sys.executable
        details = package_details(python, args.name)
        if details is None:
            raise ValueError("Package not found in this environment.")
        return details
    if args.kind == "robocop":
        from rf_explorer.audit.analysis import run_robocop_tool
        if not Path(args.path).is_dir():
            raise ValueError("The project directory was not found.")
        result = run_robocop_tool(args.path, args.action, args.config)
        if result["status"] != "complete":
            raise ValueError(result["message"])
        return result
    directory = Path(args.output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return worker._sbom({"target": args.target or "", "library": args.library or "",
                         "vulnerabilities": args.vulnerabilities}, directory)


def run_cli(argv=None, prog="rf-explorer inspect"):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser(prog).parse_args(argv)
    try:
        python = _other_interpreter(args)
        if python is not None:
            return _delegate(args, python, argv)
        adopt_target_packages(Path(args.output).resolve().parent)
        result = {"format": FORMAT, "ok": True, "data": _run(args)}
        code = 0
    except Exception as error:
        result = {"format": FORMAT, "ok": False, "error": str(error) or type(error).__name__}
        code = 1
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8")
    return code


def main():
    raise SystemExit(run_cli())


if __name__ == "__main__":
    main()
