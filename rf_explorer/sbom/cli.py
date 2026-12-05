from __future__ import annotations

import argparse
import sys

from .core import ReportError, generate


ASCII_LOGO = """
  ███████╗██████╗  ██████╗ ███╗   ███╗
  ██╔════╝██╔══██╗██╔═══██╗████╗ ████║
  ███████╗██████╔╝██║   ██║██╔████╔██║
  ╚════██║██╔══██╗██║   ██║██║╚██╔╝██║
  ███████║██████╔╝╚██████╔╝██║ ╚═╝ ██║
  ╚══════╝╚═════╝  ╚═════╝ ╚═╝     ╚═╝
    |
    Software Bill of Materials
""".strip("\n")


def main(argv: list[str] | None = None, prog: str = "rf-explorer sbom") -> int:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=ASCII_LOGO + "\n\nPython SBOM reports: HTML, Excel, JSON and optional vulnerability audit.\n"
        "The target environment does not need RF Explorer installed.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--venv", "--python", dest="target",
                        help="Target venv/conda folder or Python interpreter (default: current interpreter)")
    parser.add_argument("--library", help="Installed distribution and its transitive dependencies")
    parser.add_argument("--pyproject", help="Project metadata (environment mode)")
    parser.add_argument("--output-dir", default="reports")
    parser.add_argument("--format", dest="formats", nargs="+", choices=["html", "excel", "json"],
                        default=["html", "excel", "json"])
    parser.add_argument("--audit", action="store_true",
                        help="Query PyPI advisories with package names/versions and OSV severities with advisory IDs; no source code is sent")
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args(argv)
    print(f"\n{ASCII_LOGO}\n", file=sys.stderr)
    try:
        paths = generate(args.target, library=args.library, pyproject=args.pyproject,
                         output_dir=args.output_dir, formats=args.formats,
                         audit=args.audit, timeout=args.timeout)
    except (ReportError, OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    for path in paths:
        print(path)
    return 0
